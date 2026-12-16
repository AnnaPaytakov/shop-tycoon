"""Таблица товаров: остатки, цены, себестоимость, продажи и прогноз."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Sum

from ..models import AdaptiveParam, Game, OperationLine, OpKind, OrderStatus, PurchaseOrderLine, StockItem

SORTS = {
    "name": lambda r: r["product"].sort,
    "qty": lambda r: -r["item"].qty,
    "sold": lambda r: -r["sold_units"],
    "revenue": lambda r: -r["sold_revenue"],
    "margin": lambda r: -(r["margin"] if r["margin"] is not None else -1),
    "days": lambda r: r["days_left"] if r["days_left"] is not None else 10**9,
    "value": lambda r: -r["item"].cost_value,
}


@dataclass
class ProductFilter:
    q: str = ""
    category: str = ""
    status: str = ""
    store: str = ""
    sort: str = "name"

    @classmethod
    def from_params(cls, params, default_store: str = "") -> "ProductFilter":
        sort = params.get("sort", "name")
        return cls(
            q=(params.get("q") or "").strip(),
            category=params.get("category", ""),
            status=params.get("status", ""),
            store=params.get("store_f", default_store),
            sort=sort if sort in SORTS else "name",
        )


def rows(game: Game, f: ProductFilter, window: int = 7) -> list[dict]:
    items = StockItem.objects.filter(store__game=game, listed=True).select_related("product", "store")
    if f.store.isdigit():
        items = items.filter(store__number=int(f.store))
    if f.category:
        items = items.filter(product__category=f.category)
    items = list(items)
    if f.q:
        q = f.q.lower()
        items = [i for i in items if q in i.product.name.lower() or q in i.product.code]

    params = {(p.store_id, p.product_id): p for p in AdaptiveParam.objects.filter(store__game=game)}
    sold = defaultdict(lambda: {"units": 0, "revenue": 0})
    for r in (
        OperationLine.objects.filter(operation__game=game, operation__kind=OpKind.SALE, operation__day__gte=game.day - window)
        .values("operation__store_id", "product_id")
        .annotate(units=Sum("qty"), revenue=Sum("amount"))
    ):
        sold[(r["operation__store_id"], r["product_id"])] = {"units": r["units"], "revenue": r["revenue"]}
    incoming = defaultdict(int)
    for r in (
        PurchaseOrderLine.objects.filter(order__game=game, order__status=OrderStatus.PENDING)
        .values("order__store_id", "product_id")
        .annotate(q=Sum("qty"))
    ):
        incoming[(r["order__store_id"], r["product_id"])] = r["q"]

    result = []
    for item in items:
        key = (item.store_id, item.product_id)
        param = params.get(key)
        forecast = param.forecast if param else 0.0
        avg = round(item.cost_value / item.qty) if item.qty else None  # копейки, для показа
        margin = (item.price - avg) / item.price if avg is not None else None
        days_left = item.qty / forecast if forecast > 0.05 else None
        status = "out" if item.qty == 0 else ("low" if days_left is not None and days_left < 1 else "ok")
        if f.status and status != f.status:
            continue
        result.append(
            {
                "item": item,
                "product": item.product,
                "store": item.store,
                "param": param,
                "incoming": incoming[key],
                "avg_cost": avg,
                "margin": margin,
                "forecast": forecast,
                "days_left": days_left,
                "status": status,
                "sold_units": sold[key]["units"],
                "sold_revenue": sold[key]["revenue"],
            }
        )
    result.sort(key=SORTS[f.sort])
    return result


def totals(rows_: list[dict]) -> dict:
    return {
        "units": sum(r["item"].qty for r in rows_),
        "value": sum(r["item"].cost_value for r in rows_),
        "retail": sum(r["item"].qty * r["item"].price for r in rows_),
        "incoming": sum(r["incoming"] for r in rows_),
        "sold_units": sum(r["sold_units"] for r in rows_),
        "sold_revenue": sum(r["sold_revenue"] for r in rows_),
        "out": sum(1 for r in rows_ if r["status"] == "out"),
        "low": sum(1 for r in rows_ if r["status"] == "low"),
    }
