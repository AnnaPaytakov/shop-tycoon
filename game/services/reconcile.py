"""Сверка: балансы и отчёты против журнала операций.

Одна функция `reconcile(game)` используется в тестах, на экране «Сверка» и в
команде `manage.py reconcile`. Журнал перебирается целиком в порядке номеров
операций, всё пересчитывается заново на Python и сравнивается с тем, что
хранится в базе и что показывают отчёты.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..models import (
    CASH_SIGN,
    STOCK_SIGN,
    WALLET_SIGN,
    Game,
    Operation,
    OperationLine,
    OpKind,
    OrderStatus,
    PurchaseOrder,
    PurchaseOrderLine,
    RuleExecution,
    Source,
    StockItem,
    Store,
)
from ..money import fmt_money

MAX_PROBLEMS = 20


@dataclass
class Check:
    code: str
    title: str
    explain: str
    checked: int = 0
    problems: list[str] = field(default_factory=list)
    problem_count: int = 0

    @property
    def ok(self) -> bool:
        return self.problem_count == 0

    def fail(self, text: str) -> None:
        self.problem_count += 1
        if len(self.problems) < MAX_PROBLEMS:
            self.problems.append(text)


@dataclass
class Reconciliation:
    checks: list[Check]
    op_count: int
    line_count: int

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    @property
    def problems(self) -> list[str]:
        return [f"{c.title}: {p}" for c in self.checks for p in c.problems]


def reconcile(game: Game) -> Reconciliation:
    game.refresh_from_db()
    ops = list(
        Operation.objects.filter(game=game)
        .order_by("seq")
        .values(
            "id", "seq", "day", "store_id", "kind", "source", "amount", "cogs", "cash_delta",
            "cash_before", "cash_after", "wallet_before", "wallet_after", "group", "order_id", "rule_id",
        )
    )
    lines_by_op: dict[int, list[dict]] = defaultdict(list)
    line_count = 0
    for line in (
        OperationLine.objects.filter(operation__game=game)
        .order_by("operation__seq", "id")
        .values("operation_id", "product_id", "qty", "unit_price", "amount", "cost_amount", "stock_before", "stock_after")
    ):
        lines_by_op[line["operation_id"]].append(line)
        line_count += 1

    stores = {s.pk: s for s in Store.objects.filter(game=game)}
    checks = [
        _check_sequence(game, ops),
        _check_operation_arithmetic(ops),
        _check_line_arithmetic(ops, lines_by_op),
        _check_operation_totals(ops, lines_by_op),
        _check_cash_chain(ops, stores),
        _check_stock_chain(ops, lines_by_op, game),
        _check_wallet(ops, game),
        _check_transfers(ops),
        _check_conservation(ops, stores, game),
        _check_negative_cash(ops),
        _check_orders(game, ops, lines_by_op),
        _check_rules(game, ops),
    ]
    try:
        from .reports import cross_check  # отчёты появляются на этапе 9
    except ImportError:  # pragma: no cover
        cross_check = None
    if cross_check is not None:
        checks.append(cross_check(game, ops, lines_by_op))
    return Reconciliation(checks=checks, op_count=len(ops), line_count=line_count)


# --- отдельные проверки ------------------------------------------------------


def _check_sequence(game: Game, ops: list[dict]) -> Check:
    c = Check("sequence", "Нумерация операций", "Номера идут подряд с 1, день не убывает.")
    prev_day = 0
    for i, op in enumerate(ops, start=1):
        c.checked += 1
        if op["seq"] != i:
            c.fail(f"ожидался №{i}, найден №{op['seq']}")
        if op["day"] < prev_day:
            c.fail(f"№{op['seq']}: день {op['day']} раньше предыдущего {prev_day}")
        prev_day = op["day"]
    if game.op_seq != len(ops):
        c.fail(f"счётчик игры {game.op_seq}, а операций {len(ops)}")
    return c


def _check_operation_arithmetic(ops: list[dict]) -> Check:
    c = Check(
        "op_arith", "Касса в каждой операции",
        "«Касса после» = «касса до» ± сумма; знак задаётся типом операции. "
        "Кошелёк меняется только при выводе и вложении, на ту же сумму.",
    )
    for op in ops:
        c.checked += 1
        n = op["seq"]
        if op["amount"] <= 0:
            c.fail(f"№{n}: сумма {op['amount']} не больше нуля")
        expected = CASH_SIGN[op["kind"]] * op["amount"]
        if op["cash_delta"] != expected:
            c.fail(f"№{n}: изменение кассы {op['cash_delta']}, ожидалось {expected}")
        if op["cash_after"] != op["cash_before"] + op["cash_delta"]:
            c.fail(f"№{n}: {op['cash_before']} + {op['cash_delta']} ≠ {op['cash_after']}")
        if op["kind"] in WALLET_SIGN:
            if op["wallet_before"] is None or op["wallet_after"] is None:
                c.fail(f"№{n}: у операции владельца нет данных кошелька")
            elif op["wallet_after"] - op["wallet_before"] != WALLET_SIGN[op["kind"]] * op["amount"]:
                c.fail(f"№{n}: кошелёк изменился не на сумму операции")
            elif op["wallet_after"] - op["wallet_before"] != -op["cash_delta"]:
                c.fail(f"№{n}: деньги ушли из кассы, но не пришли в кошелёк (или наоборот)")
        elif op["wallet_before"] is not None or op["wallet_after"] is not None:
            c.fail(f"№{n}: операция не владельца меняет кошелёк")
    return c


def _check_line_arithmetic(ops: list[dict], lines_by_op: dict[int, list[dict]]) -> Check:
    c = Check(
        "line_arith", "Позиции операций",
        "Сумма строки = количество × цена; «остаток после» = «остаток до» ± количество и не меньше нуля.",
    )
    for op in ops:
        lines = lines_by_op.get(op["id"], [])
        sign = STOCK_SIGN.get(op["kind"])
        if sign is None:
            if lines:
                c.fail(f"№{op['seq']}: у операции «{op['kind']}» не должно быть товарных строк")
            continue
        if not lines:
            c.fail(f"№{op['seq']}: у товарной операции нет строк")
        for line in lines:
            c.checked += 1
            if line["qty"] <= 0:
                c.fail(f"№{op['seq']}: количество {line['qty']}")
            if line["amount"] != line["qty"] * line["unit_price"]:
                c.fail(f"№{op['seq']}: {line['qty']} × {line['unit_price']} ≠ {line['amount']}")
            if line["stock_after"] != line["stock_before"] + sign * line["qty"]:
                c.fail(f"№{op['seq']}: остаток {line['stock_before']} → {line['stock_after']} не сходится с количеством")
            if line["stock_after"] < 0:
                c.fail(f"№{op['seq']}: отрицательный остаток {line['stock_after']}")
    return c


def _check_operation_totals(ops: list[dict], lines_by_op: dict[int, list[dict]]) -> Check:
    c = Check(
        "op_totals", "Суммы операций = сумма позиций",
        "Сумма продажи и поставки равна сумме строк; себестоимость продажи — сумме себестоимостей строк; "
        "у поставки себестоимость строки равна её сумме.",
    )
    for op in ops:
        if op["kind"] not in STOCK_SIGN:
            if op["cogs"] != 0:
                c.fail(f"№{op['seq']}: себестоимость у нетоварной операции")
            continue
        c.checked += 1
        lines = lines_by_op.get(op["id"], [])
        if op["amount"] != sum(line["amount"] for line in lines):
            c.fail(f"№{op['seq']}: сумма {op['amount']} ≠ сумме строк")
        if op["kind"] == OpKind.SALE:
            if op["cogs"] != sum(line["cost_amount"] for line in lines):
                c.fail(f"№{op['seq']}: себестоимость ≠ сумме строк")
        else:
            if op["cogs"] != 0:
                c.fail(f"№{op['seq']}: у поставки не должно быть себестоимости проданного")
            for line in lines:
                if line["cost_amount"] != line["amount"]:
                    c.fail(f"№{op['seq']}: стоимость принятого товара ≠ сумме строки")
    return c


def _check_cash_chain(ops: list[dict], stores: dict[int, Store]) -> Check:
    c = Check(
        "cash_chain", "Касса точек = журнал",
        "Операции каждой точки идут цепочкой: «касса до» равна «кассе после» предыдущей операции, "
        "первая начинается с нуля, последняя совпадает с текущей кассой.",
    )
    last: dict[int, int] = defaultdict(int)
    total: dict[int, int] = defaultdict(int)
    for op in ops:
        c.checked += 1
        sid = op["store_id"]
        if op["cash_before"] != last[sid]:
            c.fail(f"№{op['seq']}: «касса до» {fmt_money(op['cash_before'])}, а после прошлой операции было {fmt_money(last[sid])}")
        last[sid] = op["cash_after"]
        total[sid] += op["cash_delta"]
    for sid, store in stores.items():
        if store.cash != last[sid]:
            c.fail(f"«{store.name}»: в кассе {fmt_money(store.cash)}, по журналу {fmt_money(last[sid])}")
        if store.cash != total[sid]:
            c.fail(f"«{store.name}»: сумма изменений по журналу {fmt_money(total[sid])} ≠ кассе")
    return c


def _check_stock_chain(ops: list[dict], lines_by_op: dict[int, list[dict]], game: Game) -> Check:
    c = Check(
        "stock_chain", "Склад = журнал",
        "Для каждого товара в каждой точке остатки идут цепочкой от нуля; текущий остаток и стоимость запаса "
        "равны итогу журнала (закупки − себестоимость проданного); при нулевом остатке стоимость ровно 0.",
    )
    last: dict[tuple[int, int], int] = defaultdict(int)
    value: dict[tuple[int, int], int] = defaultdict(int)
    for op in ops:
        sign = STOCK_SIGN.get(op["kind"])
        if sign is None:
            continue
        for line in lines_by_op.get(op["id"], []):
            c.checked += 1
            key = (op["store_id"], line["product_id"])
            if line["stock_before"] != last[key]:
                c.fail(f"№{op['seq']}: «остаток до» {line['stock_before']}, а был {last[key]}")
            last[key] = line["stock_after"]
            value[key] += sign * line["cost_amount"]
    for item in StockItem.objects.filter(store__game=game).select_related("store", "product"):
        key = (item.store_id, item.product_id)
        if item.qty != last[key]:
            c.fail(f"«{item.store.name}», {item.product.name}: на складе {item.qty}, по журналу {last[key]}")
        if item.cost_value != value[key]:
            c.fail(f"«{item.store.name}», {item.product.name}: стоимость запаса {item.cost_value}, по журналу {value[key]}")
        if item.qty == 0 and item.cost_value != 0:
            c.fail(f"«{item.store.name}», {item.product.name}: остаток 0, а стоимость {item.cost_value}")
        if item.qty < 0:
            c.fail(f"«{item.store.name}», {item.product.name}: отрицательный остаток")
    return c


def _check_wallet(ops: list[dict], game: Game) -> Check:
    c = Check(
        "wallet", "Кошелёк владельца",
        "Кошелёк = всё, что игрок забрал, − всё, что вложил обратно. Цепочка «было → стало» непрерывна.",
    )
    last = 0
    total = 0
    for op in ops:
        if op["kind"] not in WALLET_SIGN:
            continue
        c.checked += 1
        if op["wallet_before"] != last:
            c.fail(f"№{op['seq']}: «кошелёк до» {fmt_money(op['wallet_before'])}, а был {fmt_money(last)}")
        last = op["wallet_after"]
        total += WALLET_SIGN[op["kind"]] * op["amount"]
        if last < 0:
            c.fail(f"№{op['seq']}: кошелёк ушёл в минус")
    if game.owner_wallet != total or game.owner_wallet != last:
        c.fail(f"в кошельке {fmt_money(game.owner_wallet)}, по журналу {fmt_money(total)}")
    return c


def _check_transfers(ops: list[dict]) -> Check:
    c = Check(
        "transfers", "Переводы между точками",
        "Каждый перевод — пара «ушло из точки / пришло в точку» на одну сумму; сумма всех переводов равна нулю.",
    )
    groups: dict[str, list[dict]] = defaultdict(list)
    net = 0
    for op in ops:
        if op["kind"] in (OpKind.TRANSFER_OUT, OpKind.TRANSFER_IN):
            groups[op["group"]].append(op)
            net += op["cash_delta"]
    for group, items in groups.items():
        c.checked += 1
        outs = [o for o in items if o["kind"] == OpKind.TRANSFER_OUT]
        ins = [o for o in items if o["kind"] == OpKind.TRANSFER_IN]
        if not group or len(outs) != 1 or len(ins) != 1:
            c.fail(f"группа {group or '(пусто)'}: {len(outs)} списаний и {len(ins)} поступлений")
        elif outs[0]["amount"] != ins[0]["amount"] or outs[0]["store_id"] == ins[0]["store_id"]:
            c.fail(f"группа {group}: суммы или точки перевода не сходятся")
    if net != 0:
        c.fail(f"сумма всех переводов {fmt_money(net)} вместо нуля")
    return c


def _check_conservation(ops: list[dict], stores: dict[int, Store], game: Game) -> Check:
    c = Check(
        "conservation", "Деньги не берутся из ниоткуда",
        "Сумма касс всех точек + кошелёк = стартовый капитал + выручка − закупки − расходы − инвестиции.",
    )
    by_kind: dict[str, int] = defaultdict(int)
    for op in ops:
        by_kind[op["kind"]] += op["amount"]
        c.checked += 1
    expected = (
        by_kind[OpKind.CAPITAL]
        + by_kind[OpKind.SALE]
        - by_kind[OpKind.DELIVERY]
        - by_kind[OpKind.EXPENSE]
        - by_kind[OpKind.CAPEX]
    )
    actual = sum(s.cash for s in stores.values()) + game.owner_wallet
    if actual != expected:
        c.fail(f"кассы + кошелёк = {fmt_money(actual)}, по журналу должно быть {fmt_money(expected)}")
    return c


def _check_negative_cash(ops: list[dict]) -> Check:
    c = Check(
        "negative_cash", "Минус в кассе только от обязательных расходов",
        "Поставка, вывод денег, перевод и инвестиции никогда не уводят кассу в минус. "
        "В минус («кассовый разрыв») её может увести только вечернее списание аренды и зарплаты.",
    )
    for op in ops:
        c.checked += 1
        if op["cash_after"] < 0 and op["cash_delta"] < 0 and op["kind"] != OpKind.EXPENSE:
            c.fail(f"№{op['seq']}: «{op['kind']}» увела кассу в {fmt_money(op['cash_after'])}")
    return c


def _check_orders(game: Game, ops: list[dict], lines_by_op: dict[int, list[dict]]) -> Check:
    c = Check(
        "orders", "Заказы поставщикам",
        "Ожидающий заказ не двигал ни денег, ни товара. Полученный — ровно одна поставка на полученное "
        "количество; получено не больше заказанного.",
    )
    deliveries: dict[int, list[dict]] = defaultdict(list)
    for op in ops:
        if op["order_id"]:
            deliveries[op["order_id"]].append(op)
    order_lines: dict[int, list] = defaultdict(list)
    for line in PurchaseOrderLine.objects.filter(order__game=game).values("order_id", "product_id", "qty", "unit_cost", "qty_received"):
        order_lines[line["order_id"]].append(line)
    for order in PurchaseOrder.objects.filter(game=game).values("id", "status", "total"):
        c.checked += 1
        oid = order["id"]
        lines = order_lines[oid]
        delivered = deliveries.get(oid, [])
        received_total = sum(l["qty_received"] * l["unit_cost"] for l in lines)
        if order["total"] != sum(l["qty"] * l["unit_cost"] for l in lines):
            c.fail(f"заказ №{oid}: сумма заказа не равна сумме строк")
        if any(l["qty_received"] > l["qty"] for l in lines):
            c.fail(f"заказ №{oid}: получено больше, чем заказано")
        if order["status"] in (OrderStatus.PENDING, OrderStatus.CANCELLED):
            if delivered or received_total:
                c.fail(f"заказ №{oid} в статусе «{order['status']}», но по нему есть поставка")
            continue
        if len(delivered) != 1:
            c.fail(f"заказ №{oid}: {len(delivered)} поставок вместо одной")
            continue
        op = delivered[0]
        if op["kind"] != OpKind.DELIVERY or op["amount"] != received_total:
            c.fail(f"заказ №{oid}: поставка на {fmt_money(op['amount'])}, получено на {fmt_money(received_total)}")
        got = defaultdict(int)
        for line in lines_by_op.get(op["id"], []):
            got[line["product_id"]] += line["qty"]
        want = {l["product_id"]: l["qty_received"] for l in lines if l["qty_received"]}
        if dict(got) != want:
            c.fail(f"заказ №{oid}: товары в поставке не совпадают с полученными по заказу")
        if order["status"] == OrderStatus.RECEIVED and any(l["qty_received"] != l["qty"] for l in lines):
            c.fail(f"заказ №{oid} помечен полученным полностью, но получено меньше")
    return c


def _check_rules(game: Game, ops: list[dict]) -> Check:
    c = Check(
        "rules", "Операции по правилам",
        "Каждая поставка с источником «правило» ссылается на правило и на заказ, который правило создало "
        "(с записью о срабатывании).",
    )
    executions = dict(
        RuleExecution.objects.filter(game=game, order__isnull=False).values_list("order_id", "rule_id")
    )
    for op in ops:
        if op["source"] != Source.RULE:
            continue
        c.checked += 1
        if not op["rule_id"]:
            c.fail(f"№{op['seq']}: источник «правило», но правило не указано")
        elif op["kind"] != OpKind.DELIVERY:
            c.fail(f"№{op['seq']}: правило может только заказывать товар")
        elif executions.get(op["order_id"]) != op["rule_id"]:
            c.fail(f"№{op['seq']}: нет записи о срабатывании правила для этого заказа")
    return c
