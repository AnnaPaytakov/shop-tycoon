"""Автоигрок: проходит игру теми же действиями, что и человек.

Используется командой `manage.py demo_game` (готовое сохранение для проверки)
и большим тестом на тысячи операций. Никаких обходных путей: всё через
сервисы действий, правил, этапов и игрового дня.

`chaos` — генератор случайных чисел: если он передан, бот каждое утро
дополнительно делает случайные действия игрока (меняет цены, выводит и
вкладывает деньги, переводит между точками, включает и выключает правила,
сбрасывает адаптацию), чтобы проверить учёт на разнообразных данных.
"""

from __future__ import annotations

import random

from .. import config
from ..models import AutomationRule, Game, StockItem, Supplier
from . import actions, adaptation, automation, orders, progression, simulation
from .errors import GameError
from .ledger import Ledger

DISTRICT_ORDER = ["sleeping", "center", "campus", "market"]


def _switch_rules_to(game: Game, supplier: Supplier) -> None:
    AutomationRule.objects.filter(game=game, archived=False, supplier__min_batch__lte=supplier.min_batch).update(supplier=supplier)


def morning_moves(game: Game, log=None, keep_reserve: int = 30_000 * config.RUB) -> None:
    """Разумные решения владельца утром."""
    game.refresh_from_db()
    say = log or (lambda text: None)
    automation.create_default_rules(game)

    if game.stage == config.KIOSK and progression.shop_plan(game).ready:
        progression.upgrade_to_shop(game)
        _switch_rules_to(game, Supplier.objects.get(code="distributor"))
        automation.create_default_rules(game)
        say(f"день {game.day}: ларёк стал магазином")
        return

    if game.stage >= config.SHOP and game.stores.count() < config.MAX_STORES:
        plan = progression.chain_plan(game) if game.stage == config.SHOP else None
        ready = plan.ready if plan else True
        cost = progression.next_store_cost(game)
        payer, free = progression.best_free_cash(game)
        capital = 20_000 * config.RUB
        if ready and free >= cost + capital + 10_000 * config.RUB:
            taken = set(game.stores.values_list("district", flat=True))
            district = next((d for d in DISTRICT_ORDER if d not in taken), None)
            if district:
                store = progression.open_store(game, district, "", payer.pk, capital)
                say(f"день {game.day}: открыта точка «{store.name}»")
                return

    # Раз в неделю владелец забирает часть денег сверх запаса себе.
    if game.day % 7 == 0:
        ledger = Ledger(game)
        for store in game.stores.all():
            free = orders.free_cash(ledger, store)
            if free > keep_reserve * 2:
                amount = (free - keep_reserve) // 5 // 100 * 100
                if amount > 0:
                    actions.withdraw(game, store.pk, amount)
                    say(f"день {game.day}: владелец забрал {amount // 100} ₽ из «{store.name}»")


def chaos_moves(game: Game, rng: random.Random) -> None:
    """Случайные (но допустимые) действия игрока — для проверки учёта."""
    game.refresh_from_db()
    stores = list(game.stores.all())
    store = rng.choice(stores)
    roll = rng.random()
    try:
        if roll < 0.25:
            item = rng.choice(list(StockItem.objects.filter(store=store, listed=True).select_related("product")))
            pct = rng.choice([85, 95, 105, 115, 125])
            actions.set_price(game, store.pk, item.product_id, item.product.market_price * pct // 100)
        elif roll < 0.40:
            actions.withdraw(game, store.pk, rng.randint(1, 50) * 100 * config.RUB // 10)
        elif roll < 0.50 and game.owner_wallet > 0:
            actions.invest(game, store.pk, max(1, game.owner_wallet // rng.randint(2, 5)))
        elif roll < 0.60 and len(stores) > 1:
            other = rng.choice([s for s in stores if s.pk != store.pk])
            actions.transfer(game, store.pk, other.pk, rng.randint(1, 30) * 100 * config.RUB)
        elif roll < 0.70:
            rule = AutomationRule.objects.filter(game=game, archived=False).order_by("?").first()
            if rule:
                rule.enabled = not rule.enabled
                rule.save(update_fields=["enabled"])
        elif roll < 0.75:
            adaptation.reset(game, store=store)
        elif roll < 0.90:
            items = [(i.product_id, rng.randint(1, 3)) for i in StockItem.objects.filter(store=store, qty__gt=3)[:2]]
            if items:
                actions.sell(game, store.pk, items)
        else:
            market = Supplier.objects.get(code="market")
            item = rng.choice(list(StockItem.objects.filter(store=store, listed=True)))
            actions.buy(game, store.pk, market.pk, [(item.product_id, rng.randint(1, 30))])
    except GameError:
        pass  # отказ — тоже нормальный исход (не хватило денег, товара, места)
    # Выключенные правила включаем обратно, чтобы магазин не встал совсем.
    if rng.random() < 0.3:
        AutomationRule.objects.filter(game=game, archived=False, enabled=False).update(enabled=True)


def play(game: Game, days: int, log=None, chaos: random.Random | None = None) -> Game:
    for _ in range(days):
        morning_moves(game, log)
        if chaos is not None:
            chaos_moves(game, chaos)
        simulation.advance_day(game)
    game.refresh_from_db()
    return game
