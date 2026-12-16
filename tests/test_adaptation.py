import random

import pytest

from game import config
from game.domain import adaptation as model
from game.models import AdaptationLog, AdaptiveParam
from game.services import adaptation, simulation
from game.services.reconcile import reconcile

from .helpers import journal_hash, stock_up

pytestmark = pytest.mark.django_db
RUB = config.RUB
START = model.Params(1.0, 40 * RUB, 10.0)


def signal(wanted, bought, lost_stock=0, lost_price=0, price=40 * RUB):
    return model.DaySignal(wanted, bought, lost_stock, lost_price, price)


def test_empty_shelves_lower_popularity_and_full_shelves_raise_it():
    down = model.update(START, signal(10, 0, lost_stock=10), 40 * RUB)
    up = model.update(START, signal(10, 10), 40 * RUB)
    same = model.update(START, signal(0, 0), 40 * RUB)
    assert down.popularity < 1.0 < up.popularity
    assert same.popularity == 1.0


def test_parameters_stay_within_bounds_forever():
    rng = random.Random(5)
    p = START
    for _ in range(3000):
        wanted = rng.randint(0, 30)
        bought = rng.randint(0, wanted)
        price = rng.choice([10, 40, 200]) * RUB
        p = model.update(p, signal(wanted, bought, price=price), 40 * RUB)
        assert config.POP_MIN <= p.popularity <= config.POP_MAX
        assert 40 * RUB * config.REF_MIN <= p.ref_price <= 40 * RUB * config.REF_MAX
        assert p.forecast >= 0


def test_reference_price_drifts_slowly_towards_shelf_price():
    p = START
    for _ in range(14):
        p = model.update(p, signal(10, 8, lost_price=2, price=48 * RUB), 40 * RUB)
    assert 40 * RUB < p.ref_price < 48 * RUB
    assert p.ref_price > 44 * RUB  # за две недели покупатели заметно привыкли


def test_forecast_converges_to_constant_demand():
    p = model.Params(1.0, 40 * RUB, 3.0)
    for _ in range(20):
        p = model.update(p, signal(10, 10), 40 * RUB)
    assert 9.5 <= p.forecast <= 10.5


def test_day_updates_params_and_logs_signals(game, store, products):
    stock_up(game, store, {"water": 30, "chips": 10})
    simulation.advance_day(game)
    logs = AdaptationLog.objects.filter(day=1)
    assert logs.count() == 6  # все товары ларька
    gum = logs.get(product=products["gum"])  # жвачки не было на полке
    if gum.wanted:
        assert gum.lost_stock == gum.wanted and gum.bought == 0
        assert gum.pop_after < gum.pop_before
        assert "не было на полке" in gum.note


def test_long_stockout_changes_customer_behaviour(game, store, products):
    """Поведение меняется: после двух недель пустых полок товар хотят реже."""
    rows_before = {r["product"].code: r for r in adaptation.overview(store)}
    for _ in range(14):
        simulation.advance_day(game)
    rows_after = {r["product"].code: r for r in adaptation.overview(store)}
    for code in ("water", "chips"):
        assert rows_after[code]["param"].popularity < 0.6
        assert rows_after[code]["sales_now"] < rows_before[code]["sales_now"] * 0.7


def test_adaptation_and_reset_never_touch_the_journal(game, store):
    stock_up(game, store, {"water": 30})
    for _ in range(5):
        simulation.advance_day(game)
    before = journal_hash(game)
    count = adaptation.reset(game, store=store)
    assert count == 6
    assert journal_hash(game) == before
    for p in AdaptiveParam.objects.filter(store=store):
        assert (p.popularity, p.ref_price, p.forecast) == (p.popularity0, p.ref_price0, p.forecast0)
    assert AdaptationLog.objects.filter(kind="reset").count() == 6
    assert reconcile(game).ok


def test_reset_single_product(game, store, products):
    for _ in range(3):
        simulation.advance_day(game)
    adaptation.reset(game, product=products["water"])
    water = AdaptiveParam.objects.get(store=store, product=products["water"])
    chips = AdaptiveParam.objects.get(store=store, product=products["chips"])
    assert water.popularity == water.popularity0
    assert chips.popularity != chips.popularity0


def test_paused_adaptation_freezes_params(game, store):
    adaptation.set_paused(game, True)
    snapshot = list(AdaptiveParam.objects.values_list("popularity", "ref_price", "forecast"))
    for _ in range(3):
        simulation.advance_day(game)
    assert list(AdaptiveParam.objects.values_list("popularity", "ref_price", "forecast")) == snapshot
    assert not AdaptationLog.objects.exists()


def test_adaptation_page_and_reset_view(client, game, store, products):
    for _ in range(2):
        simulation.advance_day(game)
    page = client.get("/adaptation/").content.decode()
    assert "Популярность" in page and "Вода 0,5 л" in page
    client.post("/adaptation/reset/", {"scope": "product", "product": products["water"].pk})
    assert AdaptationLog.objects.filter(kind="reset", product=products["water"]).exists()
    client.post("/adaptation/pause/")
    game.refresh_from_db()
    assert game.adaptation_paused
