"""Действия игрока. Каждое — одна транзакция через сервис учёта."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db import transaction

from .. import config
from ..models import Game, Operation, PurchaseOrder, Source, StockItem, Store, Supplier
from ..money import fmt_money
from . import orders
from .errors import GameError
from .events import emit
from .ledger import Ledger


@dataclass
class ActionResult:
    title: str
    operations: list[Operation] = field(default_factory=list)
    order: PurchaseOrder | None = None
    note: str = ""


def _ledger(game: Game | int) -> Ledger:
    game_id = game if isinstance(game, int) else game.pk
    return Ledger(Game.objects.get(pk=game_id))


def buy(game: Game, store_id: int, supplier_id: int, items: list[tuple[int, int]]) -> ActionResult:
    with transaction.atomic():
        ledger = _ledger(game)
        supplier = Supplier.objects.get(pk=supplier_id)
        result = orders.place_order(ledger, store_id, supplier, items, source=Source.PLAYER)
        ops = ledger.flush()
    order = result.order
    if result.operation is not None:
        return ActionResult("Товар закуплен", ops, order)
    return ActionResult(
        "Заказ оформлен",
        ops,
        order,
        note=(
            f"Приедет утром {order.eta_day}-го дня. Оплата {fmt_money(order.total)} — при получении; "
            "до тех пор эти деньги отложены и их нельзя вывести."
        ),
    )


def sell(game: Game, store_id: int, items: list[tuple[int, int]]) -> ActionResult:
    with transaction.atomic():
        ledger = _ledger(game)
        names = []
        for product_id, qty in items:
            if qty:
                names.append(f"{ledger.product(product_id).name} ×{qty}")
        ledger.sale(store_id, items, source=Source.PLAYER, description="Продажа у прилавка: " + ", ".join(names))
        ops = ledger.flush()
    return ActionResult("Продано", ops)


def withdraw(game: Game, store_id: int, amount: int) -> ActionResult:
    with transaction.atomic():
        ledger = _ledger(game)
        store = ledger.store(store_id)
        reserved = orders.reserved_cash(store_id)
        available = max(store.cash - reserved, 0)
        if store.cash >= 0 and reserved and amount > available:
            raise GameError(
                f"Забрать можно только свободные деньги: {fmt_money(available)}. "
                f"Ещё {fmt_money(min(reserved, store.cash))} отложено на оплату заказов в пути."
            )
        ledger.withdraw(store_id, amount)
        ops = ledger.flush()
    return ActionResult(
        "Деньги у вас в кошельке",
        ops,
        note="Это не расход магазина: результат за период от вывода не меняется, уменьшается только касса.",
    )


def invest(game: Game, store_id: int, amount: int) -> ActionResult:
    with transaction.atomic():
        ledger = _ledger(game)
        ledger.invest(store_id, amount)
        ops = ledger.flush()
    return ActionResult("Деньги вложены в кассу", ops, note="Вложение — не выручка: в результат за период оно не входит.")


def transfer(game: Game, from_store_id: int, to_store_id: int, amount: int) -> ActionResult:
    with transaction.atomic():
        ledger = _ledger(game)
        if ledger.game.stage < config.CHAIN:
            raise GameError("Переводы между точками открываются на этапе «Торговая сеть».")
        available = orders.free_cash(ledger, from_store_id)
        if amount > available:
            raise GameError(f"Перевести можно только свободные деньги: {fmt_money(max(available, 0))}.")
        ledger.transfer(from_store_id, to_store_id, amount)
        ops = ledger.flush()
    return ActionResult("Перевод выполнен", ops)


PRICE_MIN_PCT, PRICE_MAX_PCT = 30, 300


def set_price(game: Game, store_id: int, product_id: int, price: int) -> StockItem:
    """Смена цены продажи. Это не операция: деньги и остатки не меняются,
    но новая цена попадает в строки будущих продаж."""
    with transaction.atomic():
        item = StockItem.objects.select_related("product", "store").get(store_id=store_id, product_id=product_id, store__game=game)
        market = item.product.market_price
        low, high = market * PRICE_MIN_PCT // 100, market * PRICE_MAX_PCT // 100
        if not low <= price <= high:
            raise GameError(
                f"Цена «{item.product.name}» должна быть от {fmt_money(low)} до {fmt_money(high)} "
                f"(рыночная {fmt_money(market)})."
            )
        old = item.price
        if old == price:
            return item
        item.price = price
        item.save(update_fields=["price"])
        game = Game.objects.get(pk=game.pk)
        emit(
            game, "price", "🏷️",
            f"«{item.store.name}»: цена «{item.product.name}» {fmt_money(old)} → {fmt_money(price)}.",
            store=item.store,
        )
    return item


def cancel_order(game: Game, order_id: int) -> PurchaseOrder:
    with transaction.atomic():
        ledger = _ledger(game)
        order = PurchaseOrder.objects.get(pk=order_id, game=game)
        orders.cancel_order(ledger, order)
        emit(ledger.game, "order", "✖️", f"Заказ №{order.pk} отменён. Отложенные {fmt_money(order.total)} снова свободны.", store=order.store)
    return order


def store_of(game: Game, store_id: int) -> Store:
    return Store.objects.get(pk=store_id, game=game)
