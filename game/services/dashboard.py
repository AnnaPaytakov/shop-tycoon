"""Данные для экранов: шапка, сцена точки, лента событий."""

from __future__ import annotations

from django.db.models import Sum

from .. import config
from ..models import AdaptiveParam, Game, GameEvent, Operation, OpKind, OrderStatus, PurchaseOrder, StockItem, Store, Supplier
from . import orders, reports


def hud(game: Game, store: Store) -> dict:
    stores = list(game.stores.all())
    reserved = orders.reserved_cash(store)
    yesterday = reports.pnl(game, None, game.day - 1, game.day - 1) if game.day > 1 else None
    return {
        "game": game,
        "store": store,
        "stores": stores,
        "total_cash": sum(s.cash for s in stores),
        "reserved": reserved,
        "free_cash": store.cash - reserved,
        "yesterday": yesterday,
        "stage_name": config.STAGE_NAMES[game.stage],
    }


def stock_rows(store: Store) -> list[dict]:
    items = list(StockItem.objects.filter(store=store, listed=True).select_related("product"))
    params = {p.product_id: p for p in AdaptiveParam.objects.filter(store=store)}
    incoming = orders.on_order(store)
    rows = []
    for item in items:
        param = params.get(item.product_id)
        forecast = param.forecast if param else 0
        days_left = item.qty / forecast if forecast > 0.05 else None
        if item.qty == 0:
            status = "out"
        elif days_left is not None and days_left < 1:
            status = "low"
        else:
            status = "ok"
        rows.append(
            {
                "item": item,
                "product": item.product,
                "param": param,
                "incoming": incoming.get(item.product_id, 0),
                "forecast": forecast,
                "days_left": days_left,
                "status": status,
                # Заполненность полки для картинки: полная полка = 3 дня спроса.
                "fill": min(100, round(100 * item.qty / max(forecast * 3, 1))) if item.qty else 0,
            }
        )
    return rows


def suppliers_for(game: Game) -> list[dict]:
    result = []
    for supplier in Supplier.objects.all():
        result.append(
            {
                "supplier": supplier,
                "open": supplier.stage <= game.stage,
                "stage_name": config.STAGE_NAMES[supplier.stage],
            }
        )
    return result


def traffic_estimate(store: Store) -> tuple[float, float]:
    """Сколько покупателей ждать в день и репутация точки (средняя популярность)."""
    from ..domain.demand import daily_traffic, reputation
    from .setup import offers_for

    items = list(StockItem.objects.filter(store=store, listed=True).select_related("product"))
    params = {p.product_id: p for p in AdaptiveParam.objects.filter(store=store)}
    rep = reputation(offers_for(store, items, params))
    return daily_traffic(store.format_spec, store.district_spec, rep), rep


def scene(game: Game, store: Store) -> dict:
    rows = stock_rows(store)
    traffic, rep = traffic_estimate(store)
    pending = list(
        PurchaseOrder.objects.filter(store=store, status=OrderStatus.PENDING).select_related("supplier").prefetch_related("lines__product")
    )
    has_trade = Operation.objects.filter(game=game, kind__in=[OpKind.SALE, OpKind.DELIVERY]).exists()
    return {
        "rows": rows,
        "pending": pending,
        "fmt": store.format_spec,
        "district": store.district_spec,
        "show_tutorial": not has_trade,
        "units": sum(r["item"].qty for r in rows),
        "incoming_units": sum(r["incoming"] for r in rows),
        "traffic": traffic,
        "reputation": rep,
    }


def events(game: Game, limit: int = 30):
    return list(GameEvent.objects.filter(game=game).select_related("store")[:limit])


def total_revenue(game: Game, store: Store | None = None) -> int:
    qs = Operation.objects.filter(game=game, kind=OpKind.SALE)
    if store is not None:
        qs = qs.filter(store=store)
    return qs.aggregate(s=Sum("amount"))["s"] or 0
