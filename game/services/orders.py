"""Заказы поставщикам.

Правила:
- Заказ — документ. Деньги и товар двигает только операция «Поставка» в
  момент прихода (оплата при получении).
- Под ожидающие заказы деньги резервируются: свободные деньги точки =
  касса − сумма заказов в пути. Заказать и вывести можно только свободные.
- Место на складе тоже резервируется: остаток + в пути + заказ ≤ вместимость.
- Оптовый рынок (срок 0) привозит сразу — заказ и поставка в одной транзакции.
- Утром приходят заказы, у которых наступил день прихода. Если к этому
  моменту в кассе меньше, чем стоит заказ (вечером списались расходы),
  принимается столько целых штук, сколько можно оплатить, остаток заказа
  отменяется.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db.models import Sum

from .. import config
from ..models import (
    AutomationRule,
    OrderStatus,
    Product,
    PurchaseOrder,
    PurchaseOrderLine,
    Source,
    Store,
    Supplier,
)
from ..money import fmt_money
from .errors import GameError
from .events import emit
from .ledger import Ledger


def reserved_cash(store: Store | int) -> int:
    store_id = store if isinstance(store, int) else store.pk
    return PurchaseOrder.objects.filter(store_id=store_id, status=OrderStatus.PENDING).aggregate(s=Sum("total"))["s"] or 0


def on_order(store: Store | int) -> dict[int, int]:
    """Сколько штук каждого товара едет в точку (id товара → количество)."""
    store_id = store if isinstance(store, int) else store.pk
    rows = (
        PurchaseOrderLine.objects.filter(order__store_id=store_id, order__status=OrderStatus.PENDING)
        .values("product_id")
        .annotate(q=Sum("qty"))
    )
    return {r["product_id"]: r["q"] for r in rows}


def free_cash(ledger: Ledger, store: Store | int) -> int:
    return ledger.store(store).cash - reserved_cash(store)


def free_space(ledger: Ledger, store: Store | int) -> int:
    store = ledger.store(store)
    return store.capacity - ledger.stock_total(store) - sum(on_order(store).values())


@dataclass
class OrderResult:
    order: PurchaseOrder
    operation: object | None  # Operation, если товар пришёл сразу


def place_order(
    ledger: Ledger,
    store: Store | int,
    supplier: Supplier,
    items: list[tuple[Product | int, int]],
    source: str = Source.PLAYER,
    rule: AutomationRule | None = None,
) -> OrderResult:
    store = ledger.store(store)
    game = ledger.game
    if supplier.stage > game.stage:
        raise GameError(
            f"«{supplier.name}» откроется на этапе «{config.STAGE_NAMES[supplier.stage]}»."
        )
    merged: dict[int, int] = {}
    for product, qty in items:
        product_id = product if isinstance(product, int) else product.pk
        merged[product_id] = merged.get(product_id, 0) + int(qty)
    merged = {pid: q for pid, q in merged.items() if q != 0}
    if not merged:
        raise GameError("Укажите, сколько штук заказать.")

    lines = []
    for product_id, qty in merged.items():
        item = ledger.stock_item(store, product_id)
        product = item.product
        if qty < 0:
            raise GameError("Количество не может быть отрицательным.")
        if qty < supplier.min_batch:
            raise GameError(
                f"{supplier.name} продаёт «{product.name}» партиями от {supplier.min_batch} шт."
            )
        lines.append((product, qty, supplier.unit_cost(product)))

    total_qty = sum(q for _, q, _ in lines)
    space = free_space(ledger, store)
    if total_qty > space:
        raise GameError(
            f"Не хватает места на складе: можно принять ещё {max(space, 0)} шт. "
            f"(вместимость {store.capacity}, с учётом товара в пути)."
        )
    if store.cash < 0:
        raise GameError(
            f"В кассе кассовый разрыв ({fmt_money(store.cash)}). Пока минус не закрыт, заказывать нельзя."
        )
    total = sum(q * c for _, q, c in lines)
    available = free_cash(ledger, store)
    if total > available:
        hint = ""
        if len(lines) == 1:
            can = max(available, 0) // lines[0][2]
            hint = f" На свободные деньги можно купить {can} шт." if can >= supplier.min_batch else ""
        reserved = store.cash - available
        reserve_note = f", из них {fmt_money(reserved)} отложено под заказы в пути" if reserved else ""
        raise GameError(
            f"Не хватает денег: заказ стоит {fmt_money(total)}, свободно {fmt_money(max(available, 0))} "
            f"(в кассе {fmt_money(store.cash)}{reserve_note}).{hint}"
        )

    order = PurchaseOrder.objects.create(
        game=game,
        store=store,
        supplier=supplier,
        created_day=ledger.day,
        eta_day=ledger.day + supplier.lead_days,
        source=source,
        rule=rule,
        total=total,
    )
    PurchaseOrderLine.objects.bulk_create(
        [PurchaseOrderLine(order=order, product=p, qty=q, unit_cost=c) for p, q, c in lines]
    )
    operation = None
    if supplier.lead_days == 0:
        operation = _receive(ledger, order)
    return OrderResult(order, operation)


def receive_due(ledger: Ledger) -> list[PurchaseOrder]:
    """Утро: принимаем заказы, у которых наступил день прихода."""
    due = list(
        PurchaseOrder.objects.filter(game=ledger.game, status=OrderStatus.PENDING, eta_day__lte=ledger.day)
        .select_related("supplier")
        .order_by("id")
    )
    for order in due:
        _receive(ledger, order)
    return due


def cancel_order(ledger: Ledger, order: PurchaseOrder) -> None:
    if order.status != OrderStatus.PENDING:
        raise GameError("Отменить можно только заказ, который ещё в пути.")
    order.status = OrderStatus.CANCELLED
    order.note = "Отменён игроком до прихода. Деньги не списывались."
    order.save(update_fields=["status", "note"])


def _receive(ledger: Ledger, order: PurchaseOrder):
    store = ledger.store(order.store_id)
    lines = list(order.lines.select_related("product").order_by("id"))
    money = max(store.cash, 0)
    space = store.capacity - ledger.stock_total(store)
    accepted = []
    for line in lines:
        can = min(line.qty, money // line.unit_cost, max(space, 0))
        if can > 0:
            accepted.append((line, can))
            money -= can * line.unit_cost
            space -= can
    operation = None
    order.received_day = ledger.day
    if not accepted:
        order.status = OrderStatus.CANCELLED
        order.note = (
            f"В кассе было {fmt_money(store.cash)} при счёте {fmt_money(order.total)}: "
            "поставщик увёз товар обратно."
        )
        emit(ledger.game, "order", "↩️", f"{order.supplier.name}: заказ №{order.pk} не принят — не хватило денег. {order.note}", store=store, day=ledger.day)
    else:
        for line, qty in accepted:
            line.qty_received = qty
        PurchaseOrderLine.objects.bulk_update([line for line, _ in accepted], ["qty_received"])
        full = all(qty == line.qty for line, qty in accepted) and len(accepted) == len(lines)
        names = ", ".join(f"{line.product.name} ×{qty}" for line, qty in accepted)
        operation = ledger.delivery(
            store,
            [(line.product, qty, line.unit_cost) for line, qty in accepted],
            source=order.source,
            description=f"Поставка от «{order.supplier.name}» (заказ №{order.pk}): {names}",
            order=order,
            rule=order.rule,
        )
        if full:
            order.status = OrderStatus.RECEIVED
        else:
            order.status = OrderStatus.PARTIAL
            order.note = (
                f"Принято на {fmt_money(operation.amount)} из {fmt_money(order.total)}: "
                "на остальное не хватило денег, эта часть заказа отменена."
            )
            emit(ledger.game, "order", "⚠️", f"Заказ №{order.pk} принят частично. {order.note}", store=store, day=ledger.day)
        if order.supplier.lead_days > 0:
            emit(ledger.game, "delivery", order.supplier.emoji, f"Пришёл заказ №{order.pk} от «{order.supplier.name}»: {names}.", store=store, day=ledger.day)
    order.save(update_fields=["status", "received_day", "note"])
    return operation
