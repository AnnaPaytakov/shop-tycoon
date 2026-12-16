"""Правила автозаказа.

Когда: каждое утро после прихода поставок, по приоритету правил.
Правило без точки («все точки») проверяется в каждой точке отдельно.
На одну пару точка × товар за утро создаётся не больше одного заказа.

Что видно игроку: запись RuleExecution с условием и решением, событие в
ленте, заказ с пометкой «правило», а при приходе — поставка с источником
«правило» (касса и склад «было → стало» в журнале).

Нехватка денег: «пропустить» или «заказать, сколько хватит» (настройка
правила); в обоих случаях решение записывается в лог срабатываний.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction
from django.db.models import Count, Max, Q, Sum

from ..domain.rules import levels, order_qty
from ..models import (
    AdaptiveParam,
    AutomationRule,
    Decision,
    Game,
    OnShort,
    OpKind,
    Operation,
    RuleExecution,
    RuleMode,
    Source,
    StockItem,
    Store,
    Supplier,
)
from ..money import fmt_money
from . import orders
from .errors import GameError
from .events import emit
from .ledger import Ledger


@dataclass
class Preview:
    store: Store
    stock: int
    incoming: int
    threshold: int
    target: int
    triggered: bool
    qty: int
    cost: int
    decision: str
    message: str


def evaluate(ledger: Ledger, rule: AutomationRule, store: Store) -> Preview | None:
    """Что сделало бы правило в точке прямо сейчас (без записи в базу)."""
    game = ledger.game
    item = ledger.stock(store).get(rule.product_id)
    if item is None or not item.listed:
        return None
    supplier = rule.supplier
    incoming = orders.on_order(store).get(rule.product_id, 0)
    param = AdaptiveParam.objects.filter(store=store, product_id=rule.product_id).first()
    forecast = param.forecast if param else 0.0
    th, tg = levels(rule.mode, rule.threshold, rule.target, forecast, supplier.lead_days, rule.safety_days, rule.cover_days)
    stock = item.qty
    name = item.product.name
    if stock + incoming > th:
        return Preview(store, stock, incoming, th, tg, False, 0, 0, "", f"«{name}»: {stock} + в пути {incoming} > порога {th} — заказ не нужен.")

    head = f"«{name}»: остаток {stock} + в пути {incoming} ≤ порог {th}"
    if supplier.stage > game.stage:
        return Preview(store, stock, incoming, th, tg, True, 0, 0, Decision.NO_MONEY, f"{head}, но поставщик «{supplier.name}» ещё закрыт.")
    qty = order_qty(stock, incoming, th, tg, supplier.min_batch)
    unit = supplier.unit_cost(item.product)
    space = orders.free_space(ledger, store)
    decision = Decision.ORDERED
    if qty > space:
        qty = space if space >= supplier.min_batch else 0
        if qty == 0:
            return Preview(store, stock, incoming, th, tg, True, 0, 0, Decision.NO_SPACE, f"{head}, но на складе нет места.")
    available = max(orders.free_cash(ledger, store), 0) if ledger.store(store).cash >= 0 else 0
    if qty * unit > available:
        need = qty * unit
        if rule.on_short == OnShort.PARTIAL:
            qty = available // unit
            decision = Decision.PARTIAL
        if rule.on_short == OnShort.SKIP or qty < supplier.min_batch or qty <= 0:
            return Preview(
                store, stock, incoming, th, tg, True, 0, 0, Decision.NO_MONEY,
                f"{head}, но не хватило денег: заказ на {fmt_money(need)}, свободно {fmt_money(available)}.",
            )
    cost = qty * unit
    when = "сразу" if supplier.lead_days == 0 else f"приедет через {supplier.lead_days} дн."
    note = " (сколько хватило денег)" if decision == Decision.PARTIAL else ""
    return Preview(
        store, stock, incoming, th, tg, True, qty, cost, decision,
        f"{head} → заказ {qty} шт. у «{supplier.name}» на {fmt_money(cost)}{note}, {when}.",
    )


def run_rules(ledger: Ledger) -> list[str]:
    game = ledger.game
    rules = list(
        AutomationRule.objects.filter(game=game, enabled=True, archived=False)
        .select_related("product", "supplier", "store")
        .order_by("priority", "id")
    )
    if not rules:
        return []
    stores = list(Store.objects.filter(game=game).order_by("number"))
    messages = []
    done: set[tuple[int, int]] = set()
    for rule in rules:
        targets = [s for s in stores if s.pk == rule.store_id] if rule.store_id else stores
        for store in targets:
            key = (store.pk, rule.product_id)
            if key in done:
                continue
            store = ledger.store(store)
            preview = evaluate(ledger, rule, store)
            if preview is None or not preview.triggered:
                continue
            done.add(key)
            order = None
            decision, message = preview.decision, preview.message
            if preview.qty > 0:
                try:
                    with transaction.atomic():
                        result = orders.place_order(
                            ledger, store, rule.supplier, [(rule.product, preview.qty)], source=Source.RULE, rule=rule
                        )
                    order = result.order
                except GameError as exc:
                    decision, message = Decision.NO_MONEY, f"«{rule.product.name}»: заказ не прошёл — {exc}"
            RuleExecution.objects.create(
                rule=rule, game=game, store=store, product=rule.product, day=ledger.day,
                stock=preview.stock, on_order=preview.incoming, threshold=preview.threshold, target=preview.target,
                decision=decision, qty=preview.qty if order else 0, cost=preview.cost if order else 0,
                order=order, message=message[:255],
            )
            prefix = f"«{store.name}»: " if len(stores) > 1 else ""
            emit(game, "rule", "🤖", f"Правило сработало. {prefix}{message}", store=store, day=ledger.day)
            messages.append(prefix + message)
    return messages


def best_supplier(game: Game) -> Supplier:
    """Поставщик для правил по умолчанию: самый дешёвый из открытых с небольшой
    партией (завод с партиями от 100 шт. оставляем на ручной выбор)."""
    return Supplier.objects.filter(stage__lte=game.stage, min_batch__lte=20).order_by("price_pct").first()


def create_default_rules(game: Game, store: Store | None = None) -> int:
    """Быстрая настройка: правило «по прогнозу» на каждый товар без правила."""
    supplier = best_supplier(game)
    covered = set(
        AutomationRule.objects.filter(game=game, archived=False)
        .filter(Q(store__isnull=True) | Q(store=store) if store else Q())
        .values_list("product_id", flat=True)
    )
    products = StockItem.objects.filter(store__game=game, listed=True).values_list("product_id", flat=True).distinct()
    created = 0
    for product_id in products:
        if product_id in covered:
            continue
        AutomationRule.objects.create(
            game=game, store=store, product_id=product_id, supplier=supplier, mode=RuleMode.FORECAST,
            on_short=OnShort.PARTIAL, created_day=game.day,
        )
        created += 1
    if created:
        emit(game, "rule", "🤖", f"Настроено правил автозаказа: {created} (по прогнозу спроса, поставщик «{supplier.name}»).")
    return created


def rule_stats(game: Game) -> dict[int, dict]:
    rows = (
        RuleExecution.objects.filter(game=game)
        .values("rule_id")
        .annotate(
            fired=Count("id"),
            ordered=Count("id", filter=Q(decision__in=[Decision.ORDERED, Decision.PARTIAL])),
            skipped=Count("id", filter=Q(decision__in=[Decision.NO_MONEY, Decision.NO_SPACE])),
            units=Sum("qty"),
            last_day=Max("day"),
        )
    )
    stats = {r["rule_id"]: dict(r) for r in rows}
    for r in (
        Operation.objects.filter(game=game, kind=OpKind.DELIVERY, source=Source.RULE)
        .values("rule_id")
        .annotate(spent=Sum("amount"), deliveries=Count("id"))
    ):
        stats.setdefault(r["rule_id"], {}).update(spent=r["spent"], deliveries=r["deliveries"])
    return stats
