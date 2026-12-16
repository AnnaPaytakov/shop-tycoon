"""Сервис учёта — единственное место, где меняются деньги и остатки.

Как это работает. `Ledger` — «сессия учёта» внутри одной транзакции:
1. при первом обращении загружает балансы точки (касса, склад);
2. каждый метод (`sale`, `delivery`, `expense`, ...) сначала проверяет всё,
   что нужно, и только потом меняет балансы в памяти и добавляет черновик
   операции с полями «было → стало». Если проверка не прошла — бросается
   `GameError`, а в памяти ничего не меняется;
3. `flush()` записывает все операции и новые балансы разом (`bulk_create`).

Одна ручная продажа и день из сотен продаж проходят через один и тот же код.
`flush()` разрешён только внутри `transaction.atomic()`: если что-то упадёт
до коммита, не сохранится ничего.

Гарантии на уровне сервиса (их же проверяет `reconcile`):
- остаток товара никогда не становится отрицательным;
- касса уходит в минус только из-за обязательных расходов (`expense`);
- кошелёк владельца не бывает отрицательным;
- склад не переполняется.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import dataclass

from django.db import connection, transaction

from ..domain.costing import cogs_for
from ..models import (
    CASH_SIGN,
    WALLET_SIGN,
    AutomationRule,
    Game,
    Operation,
    OperationLine,
    OpKind,
    Product,
    PurchaseOrder,
    Source,
    StockItem,
    Store,
)
from ..money import fmt_money
from .errors import GameError


@dataclass
class Draft:
    op: Operation
    lines: list[OperationLine]


class Ledger:
    def __init__(self, game: Game, day: int | None = None):
        self.game = game
        self.day = game.day if day is None else day
        self._stores: dict[int, Store] = {}
        self._stock: dict[int, dict[int, StockItem]] = {}
        self._products: dict[int, Product] | None = None
        self._drafts: list[Draft] = []
        self._dirty_stores: set[int] = set()
        self._dirty_stock: dict[int, StockItem] = {}
        self._game_dirty = False

    # --- загрузка ------------------------------------------------------

    def store(self, store: Store | int) -> Store:
        store_id = store if isinstance(store, int) else store.pk
        if store_id not in self._stores:
            obj = Store.objects.get(pk=store_id, game=self.game)
            self._stores[store_id] = obj
        return self._stores[store_id]

    def stock(self, store: Store | int) -> dict[int, StockItem]:
        """Склад точки: id товара → позиция (с учётом проводок этой сессии)."""
        store = self.store(store)
        if store.pk not in self._stock:
            items = StockItem.objects.filter(store=store).select_related("product")
            self._stock[store.pk] = {item.product_id: item for item in items}
        return self._stock[store.pk]

    def stock_item(self, store: Store | int, product: Product | int) -> StockItem:
        product_id = product if isinstance(product, int) else product.pk
        item = self.stock(store).get(product_id)
        if item is None:
            name = self.product(product_id).name
            raise GameError(f"Товара «{name}» нет в ассортименте этой точки.")
        return item

    def product(self, product: Product | int) -> Product:
        if self._products is None:
            self._products = Product.objects.in_bulk()
        product_id = product if isinstance(product, int) else product.pk
        return self._products[product_id]

    def stock_total(self, store: Store | int) -> int:
        return sum(item.qty for item in self.stock(store).values())

    @property
    def wallet(self) -> int:
        return self.game.owner_wallet

    # --- операции ------------------------------------------------------

    def sale(
        self,
        store: Store | int,
        items: list[tuple[Product | int, int]],
        source: str = Source.PLAYER,
        description: str | None = None,
    ) -> Operation:
        """Продажа по текущим ценам точки. Нельзя продать больше, чем есть."""
        store = self.store(store)
        wanted = self._merge(items)
        if not wanted:
            raise GameError("Не выбрано ни одного товара для продажи.")
        for product_id, qty in wanted.items():
            item = self.stock_item(store, product_id)
            if qty <= 0:
                raise GameError("Количество должно быть больше нуля.")
            if not item.listed:
                raise GameError(f"«{item.product.name}» снят с продажи в этой точке.")
            if qty > item.qty:
                raise GameError(
                    f"Нельзя продать {qty} шт. «{item.product.name}»: на складе только {item.qty} шт."
                )

        lines = []
        for product_id, qty in wanted.items():
            item = self.stock_item(store, product_id)
            cost = cogs_for(item.qty, item.cost_value, qty)
            lines.append(
                OperationLine(
                    product_id=product_id,
                    qty=qty,
                    unit_price=item.price,
                    amount=qty * item.price,
                    cost_amount=cost,
                    stock_before=item.qty,
                    stock_after=item.qty - qty,
                )
            )
            item.qty -= qty
            item.cost_value -= cost
            self._dirty_stock[item.pk] = item

        amount = sum(line.amount for line in lines)
        cogs = sum(line.cost_amount for line in lines)
        if description is None:
            description = "Продажа: " + self._items_text(lines)
        op = self._new_op(store, OpKind.SALE, source, amount, description, cogs=cogs)
        self._drafts.append(Draft(op, lines))
        return op

    def delivery(
        self,
        store: Store | int,
        items: list[tuple[Product | int, int, int]],
        source: str = Source.PLAYER,
        description: str | None = None,
        *,
        order: PurchaseOrder | None = None,
        rule: AutomationRule | None = None,
    ) -> Operation:
        """Поставка: +товар на склад и −деньги из кассы одной операцией.
        `items` — (товар, количество, цена за штуку в копейках)."""
        store = self.store(store)
        if not items:
            raise GameError("В поставке нет товаров.")
        total = 0
        added = 0
        for product, qty, unit_cost in items:
            self.stock_item(store, product)  # товар должен быть в ассортименте
            if qty <= 0 or unit_cost <= 0:
                raise GameError("Количество и цена в поставке должны быть больше нуля.")
            total += qty * unit_cost
            added += qty
        if total > store.cash:
            raise GameError(
                f"Не хватает денег на поставку: нужно {fmt_money(total)}, в кассе {fmt_money(store.cash)}."
            )
        if self.stock_total(store) + added > store.capacity:
            raise GameError(
                f"Не хватает места на складе: помещается {store.capacity} шт., "
                f"сейчас {self.stock_total(store)}, привозят {added}."
            )

        lines = []
        for product, qty, unit_cost in items:
            item = self.stock_item(store, product)
            amount = qty * unit_cost
            lines.append(
                OperationLine(
                    product_id=item.product_id,
                    qty=qty,
                    unit_price=unit_cost,
                    amount=amount,
                    cost_amount=amount,
                    stock_before=item.qty,
                    stock_after=item.qty + qty,
                )
            )
            item.qty += qty
            item.cost_value += amount
            self._dirty_stock[item.pk] = item

        if description is None:
            description = "Поставка: " + self._items_text(lines)
        op = self._new_op(store, OpKind.DELIVERY, source, total, description, order=order, rule=rule)
        self._drafts.append(Draft(op, lines))
        return op

    def expense(self, store: Store | int, amount: int, category: str, description: str) -> Operation:
        """Обязательный расход. Единственная операция, которая может увести
        кассу в минус («кассовый разрыв»)."""
        store = self.store(store)
        self._require_positive(amount)
        op = self._new_op(store, OpKind.EXPENSE, Source.SYSTEM, amount, description, category=category)
        self._drafts.append(Draft(op, []))
        return op

    def withdraw(self, store: Store | int, amount: int, description: str | None = None) -> Operation:
        """Игрок забирает деньги из кассы точки в свой кошелёк."""
        store = self.store(store)
        self._require_positive(amount)
        self._require_cash(store, amount, "забрать")
        description = description or f"Владелец забрал {fmt_money(amount)} из кассы «{store.name}»"
        op = self._new_op(store, OpKind.WITHDRAWAL, Source.PLAYER, amount, description)
        self._drafts.append(Draft(op, []))
        return op

    def invest(self, store: Store | int, amount: int, description: str | None = None) -> Operation:
        """Игрок вкладывает свои деньги из кошелька в кассу точки."""
        store = self.store(store)
        self._require_positive(amount)
        if amount > self.game.owner_wallet:
            raise GameError(
                f"В кошельке только {fmt_money(self.game.owner_wallet)}, вложить {fmt_money(amount)} нельзя."
            )
        description = description or f"Владелец вложил {fmt_money(amount)} в кассу «{store.name}»"
        op = self._new_op(store, OpKind.INVESTMENT, Source.PLAYER, amount, description)
        self._drafts.append(Draft(op, []))
        return op

    def transfer(
        self,
        source_store: Store | int,
        target_store: Store | int,
        amount: int,
        description: str | None = None,
        group: str | None = None,
    ) -> tuple[Operation, Operation]:
        """Перевод денег между кассами точек: две связанные операции."""
        src = self.store(source_store)
        dst = self.store(target_store)
        if src.pk == dst.pk:
            raise GameError("Нельзя перевести деньги в ту же точку.")
        self._require_positive(amount)
        self._require_cash(src, amount, "перевести")
        group = group or uuid.uuid4().hex
        text = description or f"Перевод {fmt_money(amount)}: «{src.name}» → «{dst.name}»"
        out = self._new_op(src, OpKind.TRANSFER_OUT, Source.PLAYER, amount, text, group=group)
        self._drafts.append(Draft(out, []))
        inc = self._new_op(dst, OpKind.TRANSFER_IN, Source.PLAYER, amount, text, group=group)
        self._drafts.append(Draft(inc, []))
        return out, inc

    def capex(
        self, store: Store | int, amount: int, category: str, description: str, group: str = ""
    ) -> Operation:
        """Инвестиции в развитие (апгрейд, открытие точки)."""
        store = self.store(store)
        self._require_positive(amount)
        self._require_cash(store, amount, "потратить")
        op = self._new_op(store, OpKind.CAPEX, Source.PLAYER, amount, description, category=category, group=group)
        self._drafts.append(Draft(op, []))
        return op

    def capital(self, store: Store | int, amount: int, description: str) -> Operation:
        """Стартовый капитал при создании игры."""
        store = self.store(store)
        self._require_positive(amount)
        op = self._new_op(store, OpKind.CAPITAL, Source.SYSTEM, amount, description)
        self._drafts.append(Draft(op, []))
        return op

    # --- запись ----------------------------------------------------------

    @property
    def pending(self) -> list[Operation]:
        return [d.op for d in self._drafts]

    def flush(self) -> list[Operation]:
        """Записывает операции и новые балансы. Только внутри транзакции."""
        if not connection.in_atomic_block:
            raise RuntimeError("Ledger.flush() можно вызывать только внутри transaction.atomic()")
        ops = [d.op for d in self._drafts]
        if ops:
            Operation.objects.bulk_create(ops)
            lines = []
            for draft in self._drafts:
                for line in draft.lines:
                    line.operation = draft.op
                    line.operation_id = draft.op.pk
                    lines.append(line)
            if lines:
                OperationLine.objects.bulk_create(lines)
        if self._dirty_stock:
            StockItem.objects.bulk_update(list(self._dirty_stock.values()), ["qty", "cost_value"])
        if self._dirty_stores:
            Store.objects.bulk_update([self._stores[i] for i in self._dirty_stores], ["cash"])
        if self._game_dirty:
            self.game.save(update_fields=["op_seq", "owner_wallet"])
        self._drafts = []
        self._dirty_stock = {}
        self._dirty_stores = set()
        self._game_dirty = False
        return ops

    # --- внутреннее ------------------------------------------------------

    def _new_op(self, store: Store, kind: str, source: str, amount: int, description: str, **extra) -> Operation:
        delta = CASH_SIGN[kind] * amount
        self.game.op_seq += 1
        self._game_dirty = True
        op = Operation(
            game=self.game,
            store=store,
            seq=self.game.op_seq,
            day=self.day,
            kind=kind,
            source=source,
            amount=amount,
            cash_delta=delta,
            cash_before=store.cash,
            cash_after=store.cash + delta,
            description=description[:255],
            **extra,
        )
        if kind in WALLET_SIGN:
            op.wallet_before = self.game.owner_wallet
            op.wallet_after = self.game.owner_wallet + WALLET_SIGN[kind] * amount
            self.game.owner_wallet = op.wallet_after
        store.cash = op.cash_after
        self._dirty_stores.add(store.pk)
        return op

    @staticmethod
    def _merge(items) -> dict[int, int]:
        merged: dict[int, int] = {}
        for product, qty in items:
            product_id = product if isinstance(product, int) else product.pk
            merged[product_id] = merged.get(product_id, 0) + int(qty)
        return merged

    @staticmethod
    def _require_positive(amount: int) -> None:
        if not isinstance(amount, int) or amount <= 0:
            raise GameError("Сумма должна быть больше нуля.")

    @staticmethod
    def _require_cash(store: Store, amount: int, verb: str) -> None:
        if store.cash < 0:
            raise GameError(
                f"В кассе «{store.name}» кассовый разрыв ({fmt_money(store.cash)}): "
                f"сначала нужно закрыть минус."
            )
        if amount > store.cash:
            raise GameError(
                f"Нельзя {verb} {fmt_money(amount)}: в кассе «{store.name}» только {fmt_money(store.cash)}."
            )

    def _items_text(self, lines: list[OperationLine]) -> str:
        return ", ".join(f"{self.product(line.product_id).name} ×{line.qty}" for line in lines)


@contextmanager
def posting(game: Game | int):
    """Короткая запись для одной операции игрока:

        with posting(game) as ledger:
            ledger.sale(store, [(water, 2)])
    """
    game_id = game if isinstance(game, int) else game.pk
    with transaction.atomic():
        fresh = Game.objects.get(pk=game_id)
        ledger = Ledger(fresh)
        yield ledger
        ledger.flush()
