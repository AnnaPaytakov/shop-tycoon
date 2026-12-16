import random

import pytest

from game import config
from game.domain import demand
from game.models import CustomerVisit, Operation, OpKind, Source, StockItem
from game.services import simulation
from game.services.reconcile import reconcile
from game.services.setup import new_game

from .helpers import journal_hash, stock_up

pytestmark = pytest.mark.django_db


def test_poisson_mean_is_close_to_lambda():
    rng = random.Random(1)
    for lam in (5, 40, 150):
        values = [demand.poisson(rng, lam) for _ in range(2000)]
        assert abs(sum(values) / len(values) - lam) < lam * 0.05 + 0.3


def test_buy_probability_falls_with_price():
    cheap = demand.buy_probability(80, 100, 1.5, 1.0)
    fair = demand.buy_probability(100, 100, 1.5, 1.0)
    dear = demand.buy_probability(130, 100, 1.5, 1.0)
    assert cheap == 1.0 or cheap > fair
    assert fair == pytest.approx(config.BASE_CONVERSION)
    assert dear < fair


def test_day_with_stock_sells_and_charges_rent(game, store):
    stock_up(game, store, {"water": 30, "chips": 15, "chocolate": 15, "soda": 15, "gum": 15, "icecream": 15})
    report = simulation.advance_day(game)
    game.refresh_from_db()
    assert game.day == 2
    assert report.customers > 0 and report.buyers > 0
    sales = Operation.objects.filter(kind=OpKind.SALE, source=Source.CUSTOMERS)
    assert sales.count() == report.buyers
    rent = Operation.objects.get(kind=OpKind.EXPENSE)
    assert rent.amount == 300 * config.RUB and rent.day == 1
    assert CustomerVisit.objects.filter(day=1).count() == report.customers
    assert reconcile(game).ok


def test_empty_shelves_mean_lost_customers_not_negative_stock(game, store):
    report = simulation.advance_day(game)
    assert report.buyers == 0
    assert report.stores[0].lost_stock > 0
    outcomes = {w["o"] for v in CustomerVisit.objects.all() for w in v.wishes}
    assert outcomes == {"nostock"}
    assert not StockItem.objects.filter(qty__lt=0).exists()
    assert reconcile(game).ok


def test_same_seed_and_actions_give_identical_journal(db):
    hashes = []
    for _ in range(2):
        game = new_game(seed=123)
        store = game.stores.get()
        for day in range(6):
            stock_up(game, store, {"water": 15, "chips": 8})
            simulation.advance_day(game)
        hashes.append(journal_hash(game))
    assert hashes[0] == hashes[1]


def test_different_seed_gives_different_journal(db):
    hashes = []
    for seed in (1, 2):
        game = new_game(seed=seed)
        stock_up(game, game.stores.get(), {"water": 30})
        simulation.advance_day(game)
        hashes.append(journal_hash(game))
    assert hashes[0] != hashes[1]


def test_cash_gap_when_rent_cannot_be_paid(game, store):
    from game.services.ledger import posting

    with posting(game) as ledger:
        ledger.withdraw(store, 4_900 * config.RUB)
    simulation.advance_day(game)
    store.refresh_from_db()
    assert store.cash == -200 * config.RUB
    assert game.events.filter(kind="cashgap").exists()
    assert reconcile(game).ok


def test_twenty_days_reconcile(game, store):
    for _ in range(20):
        store.refresh_from_db()
        if store.cash > 1_500 * config.RUB:
            stock_up(game, store, {"water": 15, "chips": 5, "chocolate": 5, "soda": 5})
        simulation.advance_day(game)
    result = reconcile(game)
    assert result.ok, result.problems
    assert result.op_count > 200


def test_fast_forward_view_runs_in_chunks(client, game, store):
    stock_up(game, store, {"water": 30})
    response = client.post("/day/fast/", {"days": "7"}, HTTP_HX_REQUEST="true")
    body = response.content.decode()
    assert "Перемотка: 5 из 7" in body
    response = client.post(
        "/day/fast/", {"days": "7", "done": "5", "from_day": "1", "ops_before": "2"}, HTTP_HX_REQUEST="true"
    )
    assert "Прошло 7 дн." in response.content.decode()
    game.refresh_from_db()
    assert game.day == 8


def test_next_day_view_shows_report(client, game, store):
    stock_up(game, store, {"water": 30})
    response = client.post("/day/next/", HTTP_HX_REQUEST="true")
    body = response.content.decode()
    assert "Итоги 1-го дня" in body
    assert "data-replay=" in body  # данные для анимации покупателей
    assert "HX-Trigger-After-Settle" not in response  # сцену обновит JS после анимации
