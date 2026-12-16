from dataclasses import replace

import pytest

from game import config
from game.models import Operation, OpKind, StockItem, Store
from game.services import actions, automation, progression, simulation
from game.services.errors import GameError
from game.services.reconcile import reconcile

from .helpers import stock_up

pytestmark = pytest.mark.django_db
RUB = config.RUB


@pytest.fixture
def easy(monkeypatch):
    """Облегчённые условия этапов, чтобы не гонять десятки дней в каждом тесте."""
    monkeypatch.setattr(config, "SHOP_MIN_DAYS", 2)
    monkeypatch.setattr(config, "SHOP_MIN_REVENUE", 1_000 * RUB)
    monkeypatch.setattr(config, "SHOP_MIN_SATISFACTION", 0.3)
    monkeypatch.setattr(config, "SHOP_UPGRADE_COST", 3_000 * RUB)
    monkeypatch.setattr(config, "CHAIN_MIN_DAYS", 2)
    monkeypatch.setattr(config, "CHAIN_MIN_RESULT", -10**9)
    monkeypatch.setattr(config, "STORE_OPEN_COST", 500 * RUB)
    monkeypatch.setattr(config, "STORE_OPEN_STEP", 300 * RUB)
    cheap_shop = replace(config.FORMATS["shop"], expenses=(config.Expense("rent", "Аренда", 150 * RUB),))
    monkeypatch.setitem(config.FORMATS, "shop", cheap_shop)


def play_days(game, store, days):
    for _ in range(days):
        store.refresh_from_db()
        if store.cash > 1_500 * RUB:
            stock_up(game, store, {"water": 25, "chips": 6, "chocolate": 6})
        simulation.advance_day(game)


def test_shop_conditions_are_not_met_at_start(game):
    plan = progression.shop_plan(game)
    assert not plan.ready
    assert [c.ok for c in plan.conditions][:3] == [False, False, False]
    with pytest.raises(GameError, match="Пока рано"):
        progression.upgrade_to_shop(game)


def test_upgrade_to_shop(game, store, easy):
    play_days(game, store, 3)
    plan = progression.shop_plan(game)
    assert plan.ready, [(c.title, c.current) for c in plan.conditions]
    op = progression.upgrade_to_shop(game)
    assert op.kind == OpKind.CAPEX and op.category == "upgrade" and op.amount == 3_000 * RUB
    game.refresh_from_db()
    store.refresh_from_db()
    assert game.stage == config.SHOP and store.fmt == "shop"
    assert store.name.startswith("Магазин")
    assert StockItem.objects.filter(store=store).count() == 14
    assert game.events.filter(kind="stage").exists()
    with pytest.raises(GameError):
        progression.upgrade_to_shop(game)
    assert reconcile(game).ok


def test_open_second_store_makes_a_chain(game, store, easy):
    play_days(game, store, 3)
    progression.upgrade_to_shop(game)
    play_days(game, store, 2)
    store.refresh_from_db()
    cash_before = store.cash
    new = progression.open_store(game, "sleeping", "Магазин в спальнике", store.pk, 500 * RUB)
    game.refresh_from_db()
    store.refresh_from_db()
    new.refresh_from_db()
    assert game.stage == config.CHAIN
    assert new.cash == 500 * RUB
    assert store.cash == cash_before - 1_000 * RUB
    group_ops = Operation.objects.filter(group__isnull=False).exclude(group="").order_by("seq")
    assert [o.kind for o in group_ops] == [OpKind.TRANSFER_OUT, OpKind.TRANSFER_IN, OpKind.CAPEX]
    assert group_ops[2].store_id == new.pk  # инвестиции записаны на новую точку
    assert StockItem.objects.filter(store=new).count() == len(config.PRODUCTS)
    assert StockItem.objects.filter(store=store).count() == len(config.PRODUCTS)
    assert progression.next_store_cost(game) == 800 * RUB
    assert reconcile(game).ok

    with pytest.raises(GameError, match="уже есть ваша точка"):
        progression.open_store(game, "sleeping", "", store.pk, 0)


def test_chain_runs_with_transfers_and_rules(game, store, easy):
    play_days(game, store, 3)
    progression.upgrade_to_shop(game)
    play_days(game, store, 2)
    new = progression.open_store(game, "campus", "", store.pk, 300 * RUB)
    actions.transfer(game, store.pk, new.pk, 200 * RUB)
    with pytest.raises(GameError, match="ту же точку"):
        actions.transfer(game, store.pk, store.pk, 1 * RUB)
    automation.create_default_rules(game)
    for _ in range(5):
        simulation.advance_day(game)
    result = reconcile(game)
    assert result.ok, result.problems
    assert Operation.objects.filter(store=new, kind=OpKind.SALE).exists()


def test_store_limit(game, store, easy, monkeypatch):
    monkeypatch.setattr(config, "MAX_STORES", 2)
    play_days(game, store, 3)
    progression.upgrade_to_shop(game)
    play_days(game, store, 2)
    progression.open_store(game, "center", "", store.pk, 0)
    with pytest.raises(GameError, match="максимум"):
        progression.open_store(game, "market", "", store.pk, 0)


def test_ready_is_announced_once(game, store, easy):
    play_days(game, store, 4)
    assert game.events.filter(kind="ready2").count() == 1


def test_growth_page_and_upgrade_button(client, game, store, easy):
    page = client.get("/growth/").content.decode()
    assert "Следующий этап: Магазин" in page and "Что изменится" in page
    response = client.post("/growth/upgrade/", follow=True)
    assert "Пока рано" in response.content.decode()
    play_days(game, store, 3)
    client.post("/growth/upgrade/")
    game.refresh_from_db()
    assert game.stage == config.SHOP
    play_days(game, store, 2)
    response = client.post("/growth/open/", {"district": "center", "name": "Центр", "payer": store.pk, "capital": "100"}, follow=True)
    assert "Открыта точка" in response.content.decode()
    assert Store.objects.count() == 2
    assert "Сравнение точек" in client.get("/growth/").content.decode()
