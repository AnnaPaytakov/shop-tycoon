"""Отчёты. Всё считается запросами к журналу операций — отдельных таблиц
с итогами нет, поэтому отчётам не с чем расходиться.

Результат за период (операционный):
    выручка − себестоимость проданного − операционные расходы (аренда, зарплата)

Не входят в результат:
    закупки (товар становится запасом и попадает в расходы через себестоимость
    при продаже), вывод и вложение денег владельцем, переводы между точками,
    стартовый капитал. Инвестиции в развитие показываются отдельной строкой.

Мост кассы за период:
    касса на начало + выручка − закупки − расходы − инвестиции
    − выведено владельцем + вложено владельцем ± переводы + капитал = касса на конец

Мост запаса (по себестоимости):
    запас на начало + закупки − себестоимость проданного = запас на конец
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Count, Q, Sum

from ..models import STOCK_SIGN, Game, Operation, OperationLine, OpKind, Store
from .reconcile import Check


@dataclass
class PnL:
    day_from: int
    day_to: int
    revenue: int = 0
    cogs: int = 0
    expenses: int = 0
    expenses_by_category: dict = field(default_factory=dict)
    capex: int = 0
    purchases: int = 0
    withdrawals: int = 0
    investments: int = 0
    transfers_in: int = 0
    transfers_out: int = 0
    capital: int = 0
    cash_start: int = 0
    cash_end: int = 0
    inventory_start: int = 0
    inventory_end: int = 0
    sales_count: int = 0
    op_count: int = 0

    @property
    def gross(self) -> int:
        return self.revenue - self.cogs

    @property
    def result(self) -> int:
        return self.gross - self.expenses

    @property
    def after_capex(self) -> int:
        return self.result - self.capex

    @property
    def margin(self) -> float | None:
        return self.gross / self.revenue if self.revenue else None

    @property
    def cash_bridge_end(self) -> int:
        """Касса на конец, посчитанная мостом от начала периода."""
        return (
            self.cash_start + self.capital + self.revenue - self.purchases - self.expenses - self.capex
            - self.withdrawals + self.investments + self.transfers_in - self.transfers_out
        )

    @property
    def inventory_bridge_end(self) -> int:
        return self.inventory_start + self.purchases - self.cogs


def _ops(game: Game, store: Store | None):
    qs = Operation.objects.filter(game=game)
    if store is not None:
        qs = qs.filter(store=store)
    return qs


def pnl(game: Game, store: Store | None = None, day_from: int | None = None, day_to: int | None = None) -> PnL:
    day_from = 1 if day_from is None else day_from
    day_to = game.day if day_to is None else day_to
    ops = _ops(game, store)
    period = ops.filter(day__gte=day_from, day__lte=day_to)
    report = PnL(day_from=day_from, day_to=day_to)

    for row in period.values("kind", "category").annotate(amount=Sum("amount"), cogs=Sum("cogs"), n=Count("id")):
        kind, amount = row["kind"], row["amount"] or 0
        report.op_count += row["n"]
        if kind == OpKind.SALE:
            report.revenue += amount
            report.cogs += row["cogs"] or 0
            report.sales_count += row["n"]
        elif kind == OpKind.EXPENSE:
            report.expenses += amount
            cat = row["category"] or "other"
            report.expenses_by_category[cat] = report.expenses_by_category.get(cat, 0) + amount
        elif kind == OpKind.CAPEX:
            report.capex += amount
        elif kind == OpKind.DELIVERY:
            report.purchases += amount
        elif kind == OpKind.WITHDRAWAL:
            report.withdrawals += amount
        elif kind == OpKind.INVESTMENT:
            report.investments += amount
        elif kind == OpKind.TRANSFER_IN:
            report.transfers_in += amount
        elif kind == OpKind.TRANSFER_OUT:
            report.transfers_out += amount
        elif kind == OpKind.CAPITAL:
            report.capital += amount

    report.cash_start = ops.filter(day__lt=day_from).aggregate(s=Sum("cash_delta"))["s"] or 0
    report.cash_end = ops.filter(day__lte=day_to).aggregate(s=Sum("cash_delta"))["s"] or 0
    report.inventory_start = _inventory_value(game, store, day_lt=day_from)
    report.inventory_end = _inventory_value(game, store, day_lt=day_to + 1)
    return report


def _inventory_value(game: Game, store: Store | None, day_lt: int) -> int:
    lines = OperationLine.objects.filter(operation__game=game, operation__day__lt=day_lt)
    if store is not None:
        lines = lines.filter(operation__store=store)
    agg = lines.aggregate(
        added=Sum("cost_amount", filter=Q(operation__kind=OpKind.DELIVERY)),
        removed=Sum("cost_amount", filter=Q(operation__kind=OpKind.SALE)),
    )
    return (agg["added"] or 0) - (agg["removed"] or 0)


def daily_series(game: Game, store: Store | None = None, day_from: int = 1, day_to: int | None = None) -> list[dict]:
    """По дням: выручка, себестоимость, расходы, результат, касса на конец дня."""
    day_to = game.day if day_to is None else day_to
    ops = _ops(game, store)
    rows = defaultdict(lambda: {"revenue": 0, "cogs": 0, "expenses": 0, "delta": 0, "sales": 0})
    for row in (
        ops.filter(day__gte=day_from, day__lte=day_to)
        .values("day", "kind")
        .annotate(amount=Sum("amount"), cogs=Sum("cogs"), delta=Sum("cash_delta"), n=Count("id"))
    ):
        r = rows[row["day"]]
        r["delta"] += row["delta"] or 0
        if row["kind"] == OpKind.SALE:
            r["revenue"] += row["amount"] or 0
            r["cogs"] += row["cogs"] or 0
            r["sales"] += row["n"]
        elif row["kind"] == OpKind.EXPENSE:
            r["expenses"] += row["amount"] or 0
    cash = ops.filter(day__lt=day_from).aggregate(s=Sum("cash_delta"))["s"] or 0
    series = []
    for day in range(day_from, day_to + 1):
        r = rows[day]
        cash += r["delta"]
        series.append(
            {
                "day": day,
                "revenue": r["revenue"],
                "cogs": r["cogs"],
                "expenses": r["expenses"],
                "result": r["revenue"] - r["cogs"] - r["expenses"],
                "cash": cash,
                "sales": r["sales"],
            }
        )
    return series


def owner_summary(game: Game) -> dict:
    agg = Operation.objects.filter(game=game).aggregate(
        withdrawn=Sum("amount", filter=Q(kind=OpKind.WITHDRAWAL)),
        invested=Sum("amount", filter=Q(kind=OpKind.INVESTMENT)),
    )
    return {
        "withdrawn": agg["withdrawn"] or 0,
        "invested": agg["invested"] or 0,
        "wallet": game.owner_wallet,
    }


def cross_check(game: Game, ops: list[dict], lines_by_op: dict[int, list[dict]]) -> Check:
    """Отчёты (запросы к базе) против прямого пересчёта журнала на Python."""
    c = Check(
        "reports", "Отчёты = журнал",
        "Выручка, себестоимость, расходы, результат и мосты кассы и запаса из отчётов совпадают с прямым "
        "пересчётом журнала — по каждой точке и по всей сети, за весь период и по половинам периода.",
    )
    stores = list(Store.objects.filter(game=game))
    last_day = max([op["day"] for op in ops], default=game.day)
    mid = max(1, last_day // 2)
    periods = [(1, last_day), (1, mid), (mid + 1, last_day)] if last_day > 1 else [(1, last_day)]
    for store in [None, *stores]:
        for day_from, day_to in periods:
            c.checked += 1
            report = pnl(game, store, day_from, day_to)
            sel = [op for op in ops if (store is None or op["store_id"] == store.pk)]
            in_period = [op for op in sel if day_from <= op["day"] <= day_to]
            revenue = sum(op["amount"] for op in in_period if op["kind"] == OpKind.SALE)
            cogs = sum(op["cogs"] for op in in_period if op["kind"] == OpKind.SALE)
            expenses = sum(op["amount"] for op in in_period if op["kind"] == OpKind.EXPENSE)
            cash_end = sum(op["cash_delta"] for op in sel if op["day"] <= day_to)
            inv_end = sum(
                STOCK_SIGN[op["kind"]] * line["cost_amount"]
                for op in sel if op["kind"] in STOCK_SIGN and op["day"] <= day_to
                for line in lines_by_op.get(op["id"], [])
            )
            where = f"«{store.name}»" if store else "сеть"
            label = f"{where}, дни {day_from}–{day_to}"
            if (report.revenue, report.cogs, report.expenses) != (revenue, cogs, expenses):
                c.fail(f"{label}: выручка/себестоимость/расходы в отчёте не равны журналу")
            if report.result != revenue - cogs - expenses:
                c.fail(f"{label}: результат не равен «выручка − себестоимость − расходы»")
            if report.cash_end != cash_end or report.cash_bridge_end != report.cash_end:
                c.fail(f"{label}: мост кассы не сходится")
            if report.inventory_end != inv_end or report.inventory_bridge_end != report.inventory_end:
                c.fail(f"{label}: мост запаса не сходится")
    # Аддитивность: сумма по точкам = сеть.
    whole = pnl(game, None, 1, last_day)
    parts = [pnl(game, s, 1, last_day) for s in stores]
    if sum(p.result for p in parts) != whole.result or sum(p.revenue for p in parts) != whole.revenue:
        c.fail("сумма отчётов по точкам не равна отчёту по сети")
    return c
