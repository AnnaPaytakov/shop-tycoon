"""Таблица товаров, финансы и сверка."""

from django.shortcuts import render

from .. import config
from ..models import OpKind, Store
from ..services import inventory, reports
from ..services import checklist
from ..services.checklist import mark
from ..services.reconcile import reconcile
from .common import game_required

PERIODS = [("1", "Вчера"), ("7", "7 дней"), ("30", "30 дней"), ("all", "Всё время")]


@game_required
def products(request):
    game = request.game
    default_store = str(request.store.number)
    f = inventory.ProductFilter.from_params(request.GET, default_store=default_store)
    rows = inventory.rows(game, f)
    context = {
        "f": f,
        "rows": rows,
        "totals": inventory.totals(rows),
        "categories": config.CATEGORIES,
        "all_stores": game.stores.all(),
        "multi": game.stores.count() > 1,
    }
    template = "game/partials/products_table.html" if request.htmx and request.htmx.target == "products-table" else "game/products.html"
    return render(request, template, context)


def _period(game, params):
    key = params.get("period", "7")
    last = game.day - 1
    day_from = (params.get("day_from") or "").strip()
    day_to = (params.get("day_to") or "").strip()
    if day_from.isdigit() or day_to.isdigit():
        start = int(day_from) if day_from.isdigit() else 1
        end = int(day_to) if day_to.isdigit() else game.day
        return "custom", max(1, start), max(1, end)
    if key == "all":
        return key, 1, game.day
    days = int(key) if key in ("1", "7", "30") else 7
    return key, max(1, last - days + 1), max(1, last)


@game_required
def finance(request):
    game = request.game
    key, day_from, day_to = _period(game, request.GET)
    store_param = request.GET.get("store_f", "")
    store = Store.objects.filter(game=game, number=int(store_param)).first() if store_param.isdigit() else None
    report = reports.pnl(game, store, day_from, day_to)
    series = reports.daily_series(game, store, day_from, day_to)
    stores = list(game.stores.all())
    per_store = [(s, reports.pnl(game, s, day_from, day_to)) for s in stores] if len(stores) > 1 and store is None else []
    base = f"?day_from={day_from}&day_to={day_to}" + (f"&store_f={store.number}" if store else "")
    context = {
        "report": report,
        "series": series,
        "period_key": key,
        "periods": PERIODS,
        "day_from": day_from,
        "day_to": day_to,
        "store_f": store,
        "all_stores": stores,
        "per_store": per_store,
        "owner": reports.owner_summary(game),
        "jbase": base,
        "K": OpKind,
        "expense_labels": config.EXPENSE_LABELS,
    }
    return render(request, "game/finance.html", context)


@game_required
def reconcile_page(request):
    result = reconcile(request.game) if request.GET.get("run") or request.htmx else None
    if result is not None and result.ok:
        mark(request.game, "reconcile_ok")
    template = "game/partials/reconcile_result.html" if request.htmx else "game/reconcile.html"
    return render(request, template, {"result": result})


@game_required
def checklist_page(request):
    items = checklist.steps(request.game)
    done = sum(1 for s in items if s.done)
    return render(request, "game/checklist.html", {"items": items, "done": done, "total": len(items)})
