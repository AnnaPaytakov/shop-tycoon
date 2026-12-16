from django.core.paginator import Paginator
from django.shortcuts import render

from ..models import OrderStatus, PurchaseOrder
from ..services import dashboard, orders
from .common import game_required


@game_required
def purchases(request):
    game, store = request.game, request.store
    status = request.GET.get("status", "")
    history = PurchaseOrder.objects.filter(game=game, store=store).select_related("supplier", "rule__product").prefetch_related("lines__product")
    if status in OrderStatus.values:
        history = history.filter(status=status)
    page = Paginator(history, 25).get_page(request.GET.get("page"))
    pending = list(
        PurchaseOrder.objects.filter(store=store, status=OrderStatus.PENDING).select_related("supplier").prefetch_related("lines__product")
    )
    context = {
        "suppliers": dashboard.suppliers_for(game),
        "pending": pending,
        "reserved": orders.reserved_cash(store),
        "page": page,
        "status": status,
        "statuses": OrderStatus.choices,
    }
    return render(request, "game/purchases.html", context)
