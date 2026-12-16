import pytest

from game import config
from game.domain.costing import cogs_for
from game.models import Operation, OperationLine, OpKind, StockItem, Store
from game.services.errors import GameError
from game.services.ledger import Ledger, posting
from game.services.reconcile import reconcile

pytestmark = pytest.mark.django_db
RUB = config.RUB


def stock_of(store, product) -> StockItem:
    return StockItem.objects.get(store=store, product=product)


def test_new_game_starts_with_capital_and_reconciles(game, store):
    op = Operation.objects.get(game=game)
    assert op.kind == OpKind.CAPITAL
    assert (op.cash_before, op.cash_after) == (0, config.START_CAPITAL)
    store.refresh_from_db()
    assert store.cash == config.START_CAPITAL
    assert reconcile(game).ok


def test_delivery_then_sale_moves_stock_and_cash(game, store, products):
    water = products["water"]
    with posting(game) as ledger:
        delivery = ledger.delivery(store, [(water, 10, 20 * RUB)])
    assert (delivery.cash_before, delivery.cash_after) == (5_000 * RUB, 4_800 * RUB)
    line = delivery.lines.get()
    assert (line.stock_before, line.stock_after) == (0, 10)

    with posting(game) as ledger:
        sale = ledger.sale(store, [(water, 3)])
    sale.refresh_from_db()
    assert sale.amount == 3 * water.market_price
    assert sale.cogs == 3 * 20 * RUB
    assert (sale.cash_before, sale.cash_after) == (4_800 * RUB, 4_800 * RUB + 3 * water.market_price)
    assert stock_of(store, water).qty == 7
    assert reconcile(game).ok


def test_cannot_sell_more_than_in_stock_and_nothing_is_written(game, store, products):
    water = products["water"]
    with posting(game) as ledger:
        ledger.delivery(store, [(water, 2, 20 * RUB)])
    ops_before = Operation.objects.count()
    with pytest.raises(GameError, match="только 2"):
        with posting(game) as ledger:
            ledger.sale(store, [(water, 3)])
    assert Operation.objects.count() == ops_before
    assert stock_of(store, water).qty == 2
    assert reconcile(game).ok


def test_failed_operation_rolls_back_whole_transaction(game, store, products):
    """Первая операция прошла проверки, вторая нет — не сохраняется ни одна."""
    water, chips = products["water"], products["chips"]
    with posting(game) as ledger:
        ledger.delivery(store, [(water, 5, 20 * RUB)])
    store.refresh_from_db()
    cash = store.cash
    with pytest.raises(GameError):
        with posting(game) as ledger:
            ledger.sale(store, [(water, 1)])
            ledger.sale(store, [(chips, 1)])  # чипсов нет
    store.refresh_from_db()
    assert store.cash == cash
    assert stock_of(store, water).qty == 5
    assert reconcile(game).ok


def test_delivery_needs_enough_cash(game, store, products):
    with pytest.raises(GameError, match="Не хватает денег"):
        with posting(game) as ledger:
            ledger.delivery(store, [(products["chips"], 100, 60 * RUB)])  # 6000 ₽ > 5000 ₽
    assert reconcile(game).ok


def test_delivery_respects_store_capacity(game, store, products):
    with pytest.raises(GameError, match="места на складе"):
        with posting(game) as ledger:
            ledger.delivery(store, [(products["gum"], 201, 1 * RUB)])


def test_average_cost_is_exact_and_zero_stock_has_zero_value(game, store, products):
    gum = products["gum"]
    with posting(game) as ledger:
        ledger.delivery(store, [(gum, 3, 10 * RUB)])
        ledger.delivery(store, [(gum, 4, 11 * RUB)])  # стоимость запаса 74 ₽ за 7 шт.
    with posting(game) as ledger:
        a = ledger.sale(store, [(gum, 2)])
        b = ledger.sale(store, [(gum, 2)])
        c = ledger.sale(store, [(gum, 3)])
    assert a.cogs + b.cogs + c.cogs == 74 * RUB
    item = stock_of(store, gum)
    assert (item.qty, item.cost_value) == (0, 0)
    assert reconcile(game).ok


@pytest.mark.parametrize("qty,value,sold,expected", [(3, 100, 1, 33), (3, 100, 2, 66), (3, 100, 3, 100), (1, 7, 1, 7)])
def test_cogs_for(qty, value, sold, expected):
    assert cogs_for(qty, value, sold) == expected


def test_withdraw_and_invest_keep_wallet_separate(game, store):
    with posting(game) as ledger:
        op = ledger.withdraw(store, 1_000 * RUB)
    assert (op.wallet_before, op.wallet_after) == (0, 1_000 * RUB)
    assert (op.cash_before, op.cash_after) == (5_000 * RUB, 4_000 * RUB)
    game.refresh_from_db()
    assert game.owner_wallet == 1_000 * RUB

    with posting(game) as ledger:
        ledger.invest(store, 400 * RUB)
    game.refresh_from_db()
    store.refresh_from_db()
    assert game.owner_wallet == 600 * RUB
    assert store.cash == 4_400 * RUB

    with pytest.raises(GameError, match="В кошельке только"):
        with posting(game) as ledger:
            ledger.invest(store, 601 * RUB)
    with pytest.raises(GameError, match="только"):
        with posting(game) as ledger:
            ledger.withdraw(store, 5_000 * RUB)
    assert reconcile(game).ok


def test_only_expense_can_make_cash_negative(game, store):
    with posting(game) as ledger:
        ledger.withdraw(store, 4_900 * RUB)
        ledger.expense(store, 300 * RUB, "rent", "Аренда")
    store.refresh_from_db()
    assert store.cash == -200 * RUB
    with pytest.raises(GameError, match="кассовый разрыв"):
        with posting(game) as ledger:
            ledger.withdraw(store, 1 * RUB)
    result = reconcile(game)
    assert result.ok, result.problems


def test_transfer_creates_linked_pair(game, store):
    second = Store.objects.create(game=game, number=2, name="Вторая", district="center", fmt="shop")
    with posting(game) as ledger:
        out, inc = ledger.transfer(store, second, 1_500 * RUB)
    assert out.group == inc.group and out.group
    assert (out.kind, inc.kind) == (OpKind.TRANSFER_OUT, OpKind.TRANSFER_IN)
    second.refresh_from_db()
    assert second.cash == 1_500 * RUB
    assert reconcile(game).ok


@pytest.mark.django_db(transaction=True)
def test_flush_outside_transaction_is_refused(game, store):
    ledger = Ledger(game)
    ledger.withdraw(store, 1 * RUB)
    with pytest.raises(RuntimeError):
        ledger.flush()


def test_reconcile_detects_tampered_balances(game, store, products):
    water = products["water"]
    with posting(game) as ledger:
        ledger.delivery(store, [(water, 5, 20 * RUB)])
    Store.objects.filter(pk=store.pk).update(cash=999)
    StockItem.objects.filter(store=store, product=water).update(qty=6)
    result = reconcile(game)
    failed = {c.code for c in result.checks if not c.ok}
    assert {"cash_chain", "stock_chain", "conservation"} <= failed


def test_reconcile_detects_edited_journal(game, store, products):
    water = products["water"]
    with posting(game) as ledger:
        ledger.delivery(store, [(water, 5, 20 * RUB)])
    OperationLine.objects.filter(product=water).update(stock_after=4)
    result = reconcile(game)
    failed = {c.code for c in result.checks if not c.ok}
    assert {"line_arith", "stock_chain"} <= failed
