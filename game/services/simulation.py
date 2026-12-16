"""Игровой день.

Игра всегда стоит в «утре дня N». Кнопка «Открыть магазин» запускает конвейер,
весь день — одна транзакция:

1. Торговля: покупатели приходят и покупают (операции SALE, источник
   «покупатели») или уходят ни с чем (видно в CustomerVisit).
2. Вечер: аренда и зарплата (EXPENSE). Касса может уйти в минус.
3. Адаптация: параметры спроса пересчитываются по данным дня.
4. Утро дня N+1: приходят заказы, срабатывают правила автозаказа.
5. Проверка условий следующего этапа развития.

Случайность детерминирована: `Random(f"{seed}:{day}:{номер точки}")`, поэтому
одно и то же сохранение при тех же действиях игрока даёт тот же журнал.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field

from django.db import transaction

from ..domain import demand
from ..models import AdaptiveParam, CustomerVisit, Game, Operation, Product, Source, Store
from ..money import fmt_money
from . import adaptation, automation, orders, progression
from .events import emit
from .ledger import Ledger


@dataclass
class Signal:
    """Что произошло с товаром в точке за день (сигналы для адаптации)."""

    wanted: int = 0  # сколько штук хотели купить
    bought: int = 0
    lost_stock: int = 0  # не купили: не было на полке
    lost_price: int = 0  # не купили: дорого
    price: int = 0  # цена на полке
    stock_open: int = 0  # остаток на начало торговли


@dataclass
class StoreDay:
    store: Store
    customers: int = 0
    buyers: int = 0
    revenue: int = 0
    cogs: int = 0
    expenses: int = 0
    lost_stock: int = 0
    lost_price: int = 0
    missing: list = field(default_factory=list)  # [(товар, штук)] чего не хватило
    cash_end: int = 0

    @property
    def result(self) -> int:
        return self.revenue - self.cogs - self.expenses


@dataclass
class DayReport:
    day: int
    stores: list[StoreDay]
    morning: list[Operation] = field(default_factory=list)
    rule_messages: list[str] = field(default_factory=list)
    adaptation_notes: list[str] = field(default_factory=list)
    stage_note: str = ""

    @property
    def revenue(self):
        return sum(s.revenue for s in self.stores)

    @property
    def result(self):
        return sum(s.result for s in self.stores)

    @property
    def customers(self):
        return sum(s.customers for s in self.stores)

    @property
    def buyers(self):
        return sum(s.buyers for s in self.stores)

    @property
    def expenses(self):
        return sum(s.expenses for s in self.stores)

    @property
    def cogs(self):
        return sum(s.cogs for s in self.stores)


def rng_for(game: Game, day: int, store: Store) -> random.Random:
    return random.Random(f"{game.seed}:{day}:{store.number}")


def trade(ledger: Ledger, store: Store, rng: random.Random) -> tuple[list[CustomerVisit], dict[int, Signal], StoreDay]:
    """Покупатели одного дня в одной точке."""
    day = ledger.day
    items = {pid: item for pid, item in ledger.stock(store).items() if item.listed}
    params = {p.product_id: p for p in AdaptiveParam.objects.filter(store=store)}
    offers = []
    signals: dict[int, Signal] = {}
    for pid, item in items.items():
        param = params.get(pid)
        offers.append(
            demand.Offer(
                product_id=pid,
                category=item.product.category,
                appeal=item.product.appeal,
                elasticity=item.product.elasticity,
                popularity=param.popularity if param else 1.0,
                price=item.price,
                ref_price=param.ref_price if param else item.product.market_price,
            )
        )
        signals[pid] = Signal(price=item.price, stock_open=item.qty)

    report = StoreDay(store=store)
    visits = []
    count = demand.poisson(rng, demand.daily_traffic(store.format_spec, store.district_spec, demand.reputation(offers)))
    for n in range(1, count + 1):
        persona = demand.pick_persona(rng, store.district_spec)
        wishes = demand.pick_wishes(rng, persona, offers)
        basket = []
        records = []
        for offer, qty in wishes:
            item = items[offer.product_id]
            sig = signals[offer.product_id]
            sig.wanted += qty
            taken = 0
            if item.qty == 0:
                outcome = "nostock"
                sig.lost_stock += qty
            elif rng.random() < demand.buy_probability(item.price, offer.ref_price, offer.elasticity, persona.price_sensitivity):
                taken = min(qty, item.qty)
                outcome = "bought" if taken == qty else "partial"
                sig.bought += taken
                sig.lost_stock += qty - taken
                basket.append((offer.product_id, taken))
            else:
                outcome = "dear"
                sig.lost_price += qty
            records.append({"p": offer.product_id, "q": qty, "b": taken, "o": outcome})
        op = None
        if basket:
            names = ", ".join(f"{items[pid].product.name} ×{q}" for pid, q in basket)
            op = ledger.sale(store, basket, source=Source.CUSTOMERS, description=f"{persona.name}: {names}")
            report.buyers += 1
            report.revenue += op.amount
            report.cogs += op.cogs
        visits.append(
            CustomerVisit(
                store=store, day=day, n=n, persona=persona.code, wishes=records,
                spent=op.amount if op else 0, operation=op,
            )
        )
    report.customers = count
    report.lost_stock = sum(s.lost_stock for s in signals.values())
    report.lost_price = sum(s.lost_price for s in signals.values())
    missing = sorted(((items[pid].product, s.lost_stock) for pid, s in signals.items() if s.lost_stock), key=lambda x: -x[1])
    report.missing = missing[:3]
    return visits, signals, report


def advance_day(game: Game | int) -> DayReport:
    """Проводит один игровой день целиком (одна транзакция)."""
    game_id = game if isinstance(game, int) else game.pk
    with transaction.atomic():
        game = Game.objects.get(pk=game_id)
        day = game.day
        ledger = Ledger(game)
        stores = [ledger.store(s.pk) for s in Store.objects.filter(game=game).order_by("number")]

        # 1. Торговля
        all_visits = []
        all_signals: dict[tuple[int, int], Signal] = {}
        store_reports = []
        for store in stores:
            visits, signals, report = trade(ledger, store, rng_for(game, day, store))
            all_visits.extend(visits)
            for pid, sig in signals.items():
                all_signals[(store.pk, pid)] = sig
            store_reports.append(report)
        ledger.flush()
        CustomerVisit.objects.bulk_create(all_visits, batch_size=500)

        # 2. Вечер: обязательные расходы
        for store, report in zip(stores, store_reports):
            for expense in store.format_spec.expenses:
                ledger.expense(store, expense.amount, expense.category, f"{expense.label}, день {day}")
                report.expenses += expense.amount
        ledger.flush()
        for store, report in zip(stores, store_reports):
            report.cash_end = store.cash
            if store.cash < 0:
                emit(
                    game, "cashgap", "🚨",
                    f"Кассовый разрыв в «{store.name}»: после аренды и зарплаты в кассе {fmt_money(store.cash)}. "
                    "Пока минус не закрыт, нельзя заказывать товар и выводить деньги. Продайте остатки, "
                    "вложите свои деньги или переведите из другой точки.",
                    store=store, day=day,
                )

        day_report = DayReport(day=day, stores=store_reports)

        # 3. Адаптация спроса по данным дня
        day_report.adaptation_notes = adaptation.update_day(game, day, all_signals)

        # 4. Итог дня в ленту
        _day_event(game, day_report)

        # 5. Утро следующего дня: поставки и правила
        game.day = day + 1
        game.save(update_fields=["day"])
        morning = Ledger(game)
        orders.receive_due(morning)
        day_report.rule_messages = automation.run_rules(morning)
        day_report.morning = morning.flush()

        # 6. Проверка условий следующего этапа (уже с учётом прошедшего дня)
        day_report.stage_note = progression.check_and_announce(game)
    return day_report


def advance_days(game: Game | int, days: int) -> list[DayReport]:
    return [advance_day(game) for _ in range(days)]


def _day_event(game: Game, report: DayReport) -> None:
    for s in report.stores:
        parts = [
            f"{s.customers} покупателей, купили {s.buyers}",
            f"выручка {fmt_money(s.revenue)}",
            f"итог дня {fmt_money(s.result, sign=True)}",
        ]
        if s.missing:
            names = ", ".join(f"{p.name} ({q})" for p, q in s.missing)
            parts.append(f"не хватило: {names}")
        emit(game, "day", "🌙", f"Итоги дня в «{s.store.name}»: " + "; ".join(parts) + ".", store=s.store, day=report.day)
