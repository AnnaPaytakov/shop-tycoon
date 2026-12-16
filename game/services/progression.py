"""Этапы развития: ларёк → магазин → торговая сеть.

Переход не автоматический: когда условия выполнены, игрок сам решает
расшириться и платит за это. Заранее видно каждое условие с прогрессом и
что изменится (в том числе что вырастут расходы).

Ларёк → магазин: отработать SHOP_MIN_DAYS дней, набрать выручку, держать
удовлетворённость покупателей и иметь свободные деньги на апгрейд.
Апгрейд — операция «Инвестиции» (CAPEX) в кассе ларька.

Магазин → сеть: отработать CHAIN_MIN_DAYS дней магазином, держать
операционный результат за 7 дней и иметь деньги на открытие точки.
Открытие точки — три операции одной группой: перевод из выбранной кассы
(стоимость + стартовые деньги) → поступление в новую точку → CAPEX новой
точки. Так затраты на открытие лежат в отчёте той точки, ради которой сделаны.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import Sum

from .. import config
from ..models import CustomerVisit, Game, GameEvent, Operation, OpKind, Store
from ..money import fmt_money
from . import orders, reports
from .errors import GameError
from .events import emit
from .ledger import Ledger
from .setup import ensure_assortment


@dataclass
class Condition:
    title: str
    current: str
    required: str
    ok: bool
    progress: float
    hint: str = ""


@dataclass
class StagePlan:
    stage: int
    title: str
    cost: int
    conditions: list[Condition]
    changes: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return all(c.ok for c in self.conditions)


def _ratio(value, need) -> float:
    if need <= 0:
        return 1.0
    return max(0.0, min(1.0, value / need))


def satisfaction(game: Game, store: Store | None = None, days: int = config.SATISFACTION_WINDOW) -> float | None:
    """Доля желаний покупателей, которые удалось выполнить, за последние дни."""
    visits = CustomerVisit.objects.filter(store__game=game, day__gte=game.day - days, day__lt=game.day)
    if store is not None:
        visits = visits.filter(store=store)
    wanted = bought = 0
    for wishes in visits.values_list("wishes", flat=True):
        for w in wishes:
            wanted += w["q"]
            bought += w["b"]
    return bought / wanted if wanted else None


def next_store_cost(game: Game) -> int:
    count = game.stores.count()
    return config.STORE_OPEN_COST + config.STORE_OPEN_STEP * (count - 1)


def best_free_cash(game: Game) -> tuple[Store, int]:
    ledger = Ledger(game)
    best = None
    for store in game.stores.all():
        free = orders.free_cash(ledger, store)
        if best is None or free > best[1]:
            best = (store, free)
    return best


def shop_plan(game: Game) -> StagePlan:
    game = Game.objects.get(pk=game.pk)  # всегда свежие данные: день мог пройти в другой транзакции
    kiosk = game.stores.get(number=1)
    worked = game.day - 1
    revenue = Operation.objects.filter(store=kiosk, kind=OpKind.SALE).aggregate(s=Sum("amount"))["s"] or 0
    sat = satisfaction(game, kiosk)
    ledger = Ledger(game)
    free = orders.free_cash(ledger, kiosk)
    cost = config.SHOP_UPGRADE_COST
    conditions = [
        Condition("Отработать дней ларьком", f"{worked}", f"{config.SHOP_MIN_DAYS}", worked >= config.SHOP_MIN_DAYS,
                  _ratio(worked, config.SHOP_MIN_DAYS), "Опыт: нужно понять, что и как продаётся."),
        Condition("Выручка ларька за всё время", fmt_money(revenue), fmt_money(config.SHOP_MIN_REVENUE),
                  revenue >= config.SHOP_MIN_REVENUE, _ratio(revenue, config.SHOP_MIN_REVENUE),
                  "Арендодатель магазина хочет видеть оборот."),
        Condition(
            f"Покупатели нашли нужное (за {config.SATISFACTION_WINDOW} дн.)",
            "нет данных" if sat is None else f"{round(sat * 100)}%", f"{round(config.SHOP_MIN_SATISFACTION * 100)}%",
            sat is not None and sat >= config.SHOP_MIN_SATISFACTION, _ratio(sat or 0, config.SHOP_MIN_SATISFACTION),
            "Доля желаний, которые удалось выполнить: держите полки полными и цены разумными.",
        ),
        Condition("Свободные деньги в кассе на апгрейд", fmt_money(free), fmt_money(cost), free >= cost,
                  _ratio(free, cost), "Апгрейд оплачивается из кассы ларька; деньги под заказы в пути не в счёт."),
    ]
    kiosk_fmt, shop_fmt = config.FORMATS["kiosk"], config.FORMATS["shop"]
    count = lambda stage: sum(1 for p in config.PRODUCTS if p.stage <= stage)  # noqa: E731
    changes = [
        ("Товаров", str(count(config.KIOSK)), str(count(config.SHOP))),
        ("Склад", f"{kiosk_fmt.capacity} шт.", f"{shop_fmt.capacity} шт."),
        ("Покупателей в день", f"~{kiosk_fmt.traffic}", f"~{shop_fmt.traffic}"),
        ("Обязательные расходы в день", fmt_money(kiosk_fmt.daily_expenses), fmt_money(shop_fmt.daily_expenses)),
        ("Поставщики", "оптовый рынок", "+ дистрибьютор (−15%, на следующий день)"),
    ]
    return StagePlan(config.SHOP, "Магазин", cost, conditions, changes)


def chain_plan(game: Game) -> StagePlan:
    game = Game.objects.get(pk=game.pk)
    worked = game.day - game.stage_since if game.stage >= config.SHOP else 0
    window = config.CHAIN_RESULT_WINDOW
    period = reports.pnl(game, None, max(1, game.day - window), game.day - 1)
    cost = next_store_cost(game)
    payer, free = best_free_cash(game)
    conditions = [
        Condition("Отработать дней магазином", str(worked), str(config.CHAIN_MIN_DAYS), worked >= config.CHAIN_MIN_DAYS,
                  _ratio(worked, config.CHAIN_MIN_DAYS), "Магазин должен стабильно работать."),
        Condition(f"Операционный результат за {window} дн.", fmt_money(period.result), fmt_money(config.CHAIN_MIN_RESULT),
                  period.result >= config.CHAIN_MIN_RESULT, _ratio(period.result, config.CHAIN_MIN_RESULT),
                  "Выручка − себестоимость − расходы: сеть открывают на прибыль, а не на последние деньги."),
        Condition("Свободные деньги на открытие точки", f"{fmt_money(free)} («{payer.name}»)", fmt_money(cost), free >= cost,
                  _ratio(free, cost), "Платит выбранная касса; стартовые деньги новой точке — по желанию."),
    ]
    changes = [
        ("Точек", "1", f"2 (до {config.MAX_STORES})"),
        ("Товаров", str(sum(1 for p in config.PRODUCTS if p.stage <= config.SHOP)), str(len(config.PRODUCTS))),
        ("Поставщики", "рынок, дистрибьютор", "+ завод (−30%, 2 дня, партии от 100 шт.)"),
        ("Расходы", "одна точка", f"+{fmt_money(config.FORMATS['shop'].daily_expenses)} в день за каждую точку"),
        ("Новое", "—", "районы с разными покупателями, переводы между кассами, сравнение точек"),
    ]
    return StagePlan(config.CHAIN, "Торговая сеть", cost, conditions, changes)


def next_plan(game: Game) -> StagePlan | None:
    if game.stage == config.KIOSK:
        return shop_plan(game)
    if game.stage == config.SHOP:
        return chain_plan(game)
    return None


def upgrade_to_shop(game: Game) -> Operation:
    with transaction.atomic():
        game = Game.objects.get(pk=game.pk)
        if game.stage != config.KIOSK:
            raise GameError("Ларёк уже стал магазином.")
        plan = shop_plan(game)
        missing = [c.title for c in plan.conditions if not c.ok]
        if missing:
            raise GameError("Пока рано: не выполнено — " + "; ".join(missing).lower() + ".")
        ledger = Ledger(game)
        kiosk = ledger.store(game.stores.get(number=1).pk)
        op = ledger.capex(kiosk, plan.cost, "upgrade", f"Апгрейд «{kiosk.name}» до магазина: ремонт, витрины, продавец")
        ledger.flush()
        kiosk.fmt = "shop"
        if kiosk.name.startswith("Ларёк"):
            kiosk.name = "Магазин" + kiosk.name[len("Ларёк"):]
        kiosk.save(update_fields=["fmt", "name"])
        game.stage = config.SHOP
        game.stage_since = game.day
        game.save(update_fields=["stage", "stage_since"])
        added = ensure_assortment(kiosk, config.SHOP)
        emit(
            game, "stage", "🏬",
            f"Теперь это магазин! Новых товаров: {len(added)}, склад {kiosk.capacity} шт., открыт дистрибьютор. "
            f"Расходы выросли до {fmt_money(kiosk.format_spec.daily_expenses)} в день — следите за продажами.",
            store=kiosk,
        )
    return op


def open_store(game: Game, district: str, name: str, payer_store_id: int, start_capital: int) -> Store:
    with transaction.atomic():
        game = Game.objects.get(pk=game.pk)
        if game.stage == config.KIOSK:
            raise GameError("Сначала превратите ларёк в магазин.")
        if game.stage == config.SHOP:
            plan = chain_plan(game)
            missing = [c.title for c in plan.conditions[:2] if not c.ok]
            if missing:
                raise GameError("Пока рано открывать сеть: не выполнено — " + "; ".join(missing).lower() + ".")
        count = game.stores.count()
        if count >= config.MAX_STORES:
            raise GameError(f"В сети уже {count} точек — это максимум.")
        if district not in config.DISTRICTS:
            raise GameError("Неизвестный район.")
        if game.stores.filter(district=district).exists():
            raise GameError("В этом районе уже есть ваша точка.")
        if start_capital < 0:
            raise GameError("Стартовые деньги не могут быть отрицательными.")
        cost = next_store_cost(game)
        ledger = Ledger(game)
        payer = ledger.store(payer_store_id)
        free = orders.free_cash(ledger, payer)
        if cost + start_capital > free:
            raise GameError(
                f"В кассе «{payer.name}» свободно {fmt_money(max(free, 0))}, а нужно {fmt_money(cost)} на открытие"
                f"{' + ' + fmt_money(start_capital) + ' стартовых денег' if start_capital else ''}."
            )
        spec = config.DISTRICTS[district]
        store = Store.objects.create(
            game=game, number=count + 1, name=(name or "").strip() or f"Магазин: {spec.name}",
            district=district, fmt="shop", opened_day=game.day,
        )
        became_chain = game.stage < config.CHAIN
        if became_chain:
            game.stage = config.CHAIN
            game.stage_since = game.day
            game.save(update_fields=["stage", "stage_since"])
            for s in game.stores.exclude(pk=store.pk):
                ensure_assortment(s, config.CHAIN)
        ensure_assortment(store, config.CHAIN)
        group = uuid.uuid4().hex
        ledger.transfer(
            payer, store, cost + start_capital,
            description=f"Открытие точки «{store.name}»: стоимость {fmt_money(cost)}"
                        + (f" + стартовые деньги {fmt_money(start_capital)}" if start_capital else ""),
            group=group,
        )
        ledger.capex(ledger.store(store.pk), cost, "open", f"Открытие точки «{store.name}» ({spec.name}): аренда, ремонт, оборудование", group=group)
        ledger.flush()
        emit(
            game, "stage", "🏙️",
            (f"Бизнес стал торговой сетью! " if became_chain else "")
            + f"Открыта точка «{store.name}» ({spec.emoji} {spec.name}): {spec.note} "
            f"Не забудьте закупить товар и настроить правила.",
            store=store,
        )
    return store


def check_and_announce(game: Game) -> str:
    """В конце дня: сообщить один раз, что можно расширяться."""
    plan = next_plan(game)
    if plan is None or not plan.ready:
        return ""
    kind = f"ready{plan.stage}"
    if GameEvent.objects.filter(game=game, kind=kind).exists():
        return ""
    text = f"Все условия выполнены — можно перейти на этап «{plan.title}» (раздел «Развитие»)."
    emit(game, kind, "🏆", text)
    return text
