import pytest

from game import config
from game.domain.rules import levels, order_qty
from game.models import (
    AdaptiveParam,
    AutomationRule,
    Decision,
    OnShort,
    Operation,
    OpKind,
    OrderStatus,
    PurchaseOrder,
    RuleExecution,
    RuleMode,
    Source,
    StockItem,
)
from game.services import automation, simulation
from game.services.ledger import posting
from game.services.reconcile import reconcile

from .helpers import stock_up
from .test_orders import make_shop

pytestmark = pytest.mark.django_db
RUB = config.RUB


def rule(game, products, suppliers, code="water", **kw):
    defaults = dict(game=game, product=products[code], supplier=suppliers["market"], mode=RuleMode.FIXED, threshold=5, target=25)
    defaults.update(kw)
    return AutomationRule.objects.create(**defaults)


def morning(game):
    with posting(game) as ledger:
        return automation.run_rules(ledger)


def test_levels_and_quantity():
    assert levels("fixed", 5, 25, 99, 1, 1, 3) == (5, 25)
    assert levels("forecast", 0, 0, 10.2, 1, 1, 3) == (21, 41)
    assert levels("forecast", 0, 0, 0, 0, 1, 3) == (0, 1)
    assert order_qty(stock=3, on_order=0, threshold=5, target=25, min_batch=1) == 22
    assert order_qty(stock=3, on_order=10, threshold=5, target=25, min_batch=1) == 0
    assert order_qty(stock=0, on_order=0, threshold=5, target=10, min_batch=20) == 20


def test_rule_orders_when_stock_is_low_and_logs_everything(game, store, products, suppliers):
    r = rule(game, products, suppliers)
    messages = morning(game)
    assert len(messages) == 1 and "остаток 0" in messages[0]
    execution = RuleExecution.objects.get()
    assert execution.decision == Decision.ORDERED and execution.qty == 25
    delivery = Operation.objects.get(kind=OpKind.DELIVERY)
    assert delivery.source == Source.RULE and delivery.rule_id == r.pk
    assert delivery.lines.get().stock_after == 25
    assert game.events.filter(kind="rule").exists()
    assert reconcile(game).ok


def test_rule_does_not_fire_above_threshold(game, store, products, suppliers):
    stock_up(game, store, {"water": 10})
    rule(game, products, suppliers)
    assert morning(game) == []
    assert not RuleExecution.objects.exists()


def test_goods_in_transit_prevent_duplicate_orders(game, store, products, suppliers):
    make_shop(game, store)
    rule(game, products, suppliers, code="milk", supplier=suppliers["distributor"], threshold=5, target=30)
    morning(game)
    assert PurchaseOrder.objects.filter(status=OrderStatus.PENDING).count() == 1
    morning(game)  # заказ ещё едет: остаток 0 + в пути 30 > порога 5
    assert PurchaseOrder.objects.count() == 1


def test_disabled_rule_never_fires(game, store, products, suppliers):
    rule(game, products, suppliers, enabled=False)
    assert morning(game) == []


def test_one_order_per_product_per_morning(game, store, products, suppliers):
    rule(game, products, suppliers, priority=1)
    rule(game, products, suppliers, priority=2, target=40)
    morning(game)
    assert RuleExecution.objects.count() == 1
    assert RuleExecution.objects.get().rule.priority == 1


def test_no_money_skip_and_partial(game, store, products, suppliers):
    with posting(game) as ledger:
        ledger.withdraw(store, 4_900 * RUB)  # в кассе 100 ₽
    rule(game, products, suppliers, code="chips", threshold=5, target=20, on_short=OnShort.SKIP)  # 60 ₽ × 20
    rule(game, products, suppliers, code="water", threshold=5, target=20, on_short=OnShort.PARTIAL)  # 20 ₽ × 20
    morning(game)
    chips = RuleExecution.objects.get(product=products["chips"])
    water = RuleExecution.objects.get(product=products["water"])
    assert chips.decision == Decision.NO_MONEY and chips.order is None
    assert "не хватило денег" in chips.message
    assert water.decision == Decision.PARTIAL and water.qty == 5  # 100 ₽ / 20 ₽
    assert StockItem.objects.get(store=store, product=products["water"]).qty == 5
    assert reconcile(game).ok


def test_forecast_mode_follows_adaptive_forecast(game, store, products, suppliers):
    water = products["water"]
    AdaptiveParam.objects.filter(store=store, product=water).update(forecast=12.0)
    rule(game, products, suppliers, mode=RuleMode.FORECAST, safety_days=1, cover_days=3)
    morning(game)
    e = RuleExecution.objects.get()
    assert (e.threshold, e.target, e.qty) == (12, 36, 36)


def test_rules_keep_store_stocked_over_many_days(game, store):
    automation.create_default_rules(game)
    for _ in range(12):
        simulation.advance_day(game)
    result = reconcile(game)
    assert result.ok, result.problems
    assert Operation.objects.filter(source=Source.RULE).count() > 5
    store.refresh_from_db()
    assert store.cash > 0


def test_rules_page_create_preview_toggle_delete(client, game, store, products, suppliers):
    water = products["water"]
    form = {
        "product": water.pk, "scope": "1", "supplier": suppliers["market"].pk, "mode": "fixed",
        "threshold": "5", "target": "30", "safety_days": "1", "cover_days": "3", "on_short": "partial", "priority": "100",
    }
    preview = client.post("/rules/preview/", form, HTTP_HX_REQUEST="true").content.decode()
    assert "заказ 30 шт." in preview
    response = client.post("/rules/new/", form)
    assert response.status_code == 302
    r = AutomationRule.objects.get()
    bad = client.post(f"/rules/{r.pk}/", {**form, "target": "3"})
    assert "должно быть больше порога" in bad.content.decode()
    client.post(f"/rules/{r.pk}/toggle/")
    r.refresh_from_db()
    assert not r.enabled
    client.post(f"/rules/{r.pk}/toggle/")
    morning(game)  # правило создало заказ — теперь его нельзя удалить, только в архив
    client.post(f"/rules/{r.pk}/delete/")
    r.refresh_from_db()
    assert r.archived and not r.enabled
    assert client.get("/rules/").status_code == 200
    quick = client.post("/rules/quick/")
    assert quick.status_code == 302
    assert AutomationRule.objects.filter(archived=False).count() == 6
