"""Проверки на больших объёмах: тысячи операций со случайными действиями игрока.

Быстрая версия входит в обычный прогон `pytest`. Полная (десятки тысяч
операций, несколько seed) запускается отдельно: `pytest -m slow`.
"""

import random

import pytest

from game import config
from game.models import Operation, OpKind, Source, Store
from game.services import autoplay
from game.services.ledger import Ledger, posting
from game.services.reconcile import reconcile
from game.services.setup import new_game

from .helpers import journal_hash, stock_up

RUB = config.RUB


@pytest.fixture
def quick_progress(monkeypatch):
    """Быстрые этапы, чтобы за 25 дней дойти до сети из нескольких точек."""
    monkeypatch.setattr(config, "SHOP_MIN_DAYS", 4)
    monkeypatch.setattr(config, "SHOP_MIN_REVENUE", 8_000 * RUB)
    monkeypatch.setattr(config, "SHOP_UPGRADE_COST", 6_000 * RUB)
    monkeypatch.setattr(config, "CHAIN_MIN_DAYS", 4)
    monkeypatch.setattr(config, "CHAIN_MIN_RESULT", 0)
    monkeypatch.setattr(config, "STORE_OPEN_COST", 8_000 * RUB)
    monkeypatch.setattr(config, "STORE_OPEN_STEP", 2_000 * RUB)


@pytest.mark.django_db
def test_thousands_of_operations_with_random_actions_reconcile(quick_progress):
    game = new_game(seed=777)
    autoplay.play(game, 25, chaos=random.Random(777))
    result = reconcile(game)
    assert result.ok, result.problems
    assert result.op_count > 2_000
    assert game.stores.count() >= 2
    kinds = set(Operation.objects.filter(game=game).values_list("kind", flat=True))
    assert {OpKind.SALE, OpKind.DELIVERY, OpKind.EXPENSE, OpKind.WITHDRAWAL, OpKind.CAPEX, OpKind.TRANSFER_OUT} <= kinds
    assert Operation.objects.filter(game=game, source=Source.RULE).exists()


@pytest.mark.django_db
def test_one_session_and_many_sessions_give_the_same_journal():
    """Пакетная проводка (как в игровом дне) и проводка по одной (как кнопки
    игрока) дают одинаковый журнал."""
    hashes = []
    for batch in (True, False):
        game = new_game(seed=5)
        store = game.stores.get()
        stock_up(game, store, {"water": 50, "chips": 30})
        water, chips = store.stock.get(product__code="water").product, store.stock.get(product__code="chips").product
        sales = [[(water, 2)], [(chips, 1), (water, 1)], [(water, 3)], [(chips, 4)]] * 5
        if batch:
            with posting(game) as ledger:
                for items in sales:
                    ledger.sale(store, items)
        else:
            for items in sales:
                with posting(game) as ledger:
                    ledger.sale(store, items)
        hashes.append(journal_hash(game))
    assert hashes[0] == hashes[1]


@pytest.mark.django_db
def test_state_lives_only_in_database(game, store):
    """«Перезапуск»: новый объект игры из базы видит те же балансы, что и журнал."""
    stock_up(game, store, {"water": 10})
    from django.db import connection

    connection.close()  # как будто сервер перезапустили
    fresh = Store.objects.get(pk=store.pk)
    assert fresh.cash == Operation.objects.filter(store=fresh).order_by("-seq").first().cash_after
    assert Ledger(fresh.game).stock(fresh)[store.stock.get(product__code="water").product_id].qty == 10


@pytest.mark.slow
@pytest.mark.django_db
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_full_game_with_chaos_reconciles(seed):
    game = new_game(seed=seed)
    autoplay.play(game, 70, chaos=random.Random(seed))
    result = reconcile(game)
    assert result.ok, result.problems
    assert result.op_count > 10_000
    assert game.stage == config.CHAIN
