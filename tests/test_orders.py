import pytest

from game import config
from game.models import Operation, OpKind, OrderStatus, PurchaseOrder, StockItem
from game.services import actions, simulation
from game.services.errors import GameError
from game.services.ledger import Ledger, posting
from game.services.orders import free_cash, on_order, place_order, reserved_cash
from game.services.reconcile import reconcile
from game.services.setup import ensure_assortment

pytestmark = pytest.mark.django_db
RUB = config.RUB


def make_shop(game, store):
    """Перевести игру на этап «Магазин» без условий (для проверки поставщиков)."""
    game.stage = config.SHOP
    game.save(update_fields=["stage"])
    store.fmt = "shop"
    store.save(update_fields=["fmt"])
    ensure_assortment(store, config.SHOP)


def test_market_order_is_delivered_immediately(game, store, products, suppliers):
    with posting(game) as ledger:
        result = place_order(ledger, store, suppliers["market"], [(products["water"], 10)])
    assert result.order.status == OrderStatus.RECEIVED
    assert result.operation.kind == OpKind.DELIVERY
    assert result.operation.order_id == result.order.pk
    assert reconcile(game).ok


def test_locked_supplier_is_refused(game, store, products, suppliers):
    with pytest.raises(GameError, match="откроется на этапе"):
        with posting(game) as ledger:
            place_order(ledger, store, suppliers["distributor"], [(products["water"], 20)])


def test_distributor_order_waits_and_reserves_money(game, store, products, suppliers):
    make_shop(game, store)
    milk = products["milk"]
    with posting(game) as ledger:
        result = place_order(ledger, store, suppliers["distributor"], [(milk, 20)])
    order = result.order
    cost = suppliers["distributor"].unit_cost(milk) * 20
    assert result.operation is None
    assert order.status == OrderStatus.PENDING and order.eta_day == 2
    assert Operation.objects.filter(kind=OpKind.DELIVERY).count() == 0
    store.refresh_from_db()
    assert store.cash == config.START_CAPITAL  # деньги не списаны
    assert reserved_cash(store) == cost
    assert on_order(store) == {milk.pk: 20}

    # Отложенные деньги нельзя вывести.
    with pytest.raises(GameError, match="отложено"):
        actions.withdraw(game, store.pk, config.START_CAPITAL)

    # Утром следующего дня заказ приходит.
    simulation.advance_day(game)
    order.refresh_from_db()
    assert order.status == OrderStatus.RECEIVED and order.received_day == 2
    delivery = Operation.objects.get(kind=OpKind.DELIVERY)
    assert delivery.day == 2 and delivery.amount == cost
    assert StockItem.objects.get(store=store, product=milk).qty == 20
    assert reserved_cash(store) == 0
    assert reconcile(game).ok


def test_min_batch_is_enforced(game, store, products, suppliers):
    make_shop(game, store)
    with pytest.raises(GameError, match="партиями от 20"):
        with posting(game) as ledger:
            place_order(ledger, store, suppliers["distributor"], [(products["milk"], 5)])


def test_second_order_cannot_spend_reserved_money(game, store, products, suppliers):
    make_shop(game, store)
    coffee = products["coffee"]  # 250 ₽ × 0.85 = 212,50 ₽
    with posting(game) as ledger:
        place_order(ledger, store, suppliers["distributor"], [(coffee, 20)])  # 4250 ₽
    with pytest.raises(GameError, match="отложено под заказы в пути"):
        with posting(game) as ledger:
            place_order(ledger, store, suppliers["market"], [(products["water"], 40)])  # 800 ₽ > 750 ₽ свободных
    with posting(game) as ledger:
        assert free_cash(ledger, store) == 750 * RUB


def test_partial_delivery_when_cash_dropped_before_arrival(game, store, products, suppliers):
    make_shop(game, store)
    coffee = products["coffee"]
    with posting(game) as ledger:
        place_order(ledger, store, suppliers["distributor"], [(coffee, 20)])  # 4250 ₽, отложено
    # Вечером магазин платит аренду и зарплату (2000 ₽): к утру в кассе 3000 ₽.
    simulation.advance_day(game)
    order = PurchaseOrder.objects.get()
    assert order.status == OrderStatus.PARTIAL
    line = order.lines.get()
    unit = suppliers["distributor"].unit_cost(coffee)
    assert line.qty_received == (3_000 * RUB) // unit == 14
    delivery = Operation.objects.get(kind=OpKind.DELIVERY)
    assert delivery.amount == 14 * unit
    assert "частично" in game.events.filter(kind="order").first().text
    assert reconcile(game).ok


def test_order_cancelled_when_no_money_at_all(game, store, products, suppliers):
    make_shop(game, store)
    with posting(game) as ledger:
        place_order(ledger, store, suppliers["distributor"], [(products["coffee"], 20)])
    # Уводим кассу в минус расходами, минуя резерв (так бывает при долгих простоях).
    with posting(game) as ledger:
        ledger.expense(store, 5_500 * RUB, "rent", "Тест: большой расход")
    simulation.advance_day(game)
    order = PurchaseOrder.objects.get()
    assert order.status == OrderStatus.CANCELLED
    assert "увёз товар обратно" in order.note
    assert not Operation.objects.filter(kind=OpKind.DELIVERY).exists()
    assert reconcile(game).ok


def test_capacity_counts_goods_in_transit(game, store, products, suppliers):
    make_shop(game, store)
    with posting(game) as ledger:
        place_order(ledger, store, suppliers["distributor"], [(products["water"], 200)])  # 3400 ₽
    ledger = Ledger(game)
    assert ledger.store(store).capacity == 1500
    with pytest.raises(GameError, match="места на складе"):
        with posting(game) as ledger:
            place_order(ledger, store, suppliers["market"], [(products["gum"], 1_301)])


def test_cancel_pending_order_frees_reserve(game, store, products, suppliers):
    make_shop(game, store)
    with posting(game) as ledger:
        result = place_order(ledger, store, suppliers["distributor"], [(products["milk"], 20)])
    actions.cancel_order(game, result.order.pk)
    assert reserved_cash(store) == 0
    result.order.refresh_from_db()
    assert result.order.status == OrderStatus.CANCELLED
    simulation.advance_day(game)
    assert not Operation.objects.filter(kind=OpKind.DELIVERY).exists()
    assert reconcile(game).ok


def test_purchases_page(client, game, store, products, suppliers):
    make_shop(game, store)
    with posting(game) as ledger:
        place_order(ledger, store, suppliers["distributor"], [(products["milk"], 20)])
    body = client.get("/purchases/").content.decode()
    assert "В пути" in body and "Дистрибьютор" in body
