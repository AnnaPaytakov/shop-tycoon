from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .. import config
from ..models import AdaptationLog, Product
from ..services import adaptation, dashboard
from ..services.checklist import mark
from .common import game_required


@game_required
def adaptation_page(request):
    game, store = request.game, request.store
    mark(game, "adaptation")
    product_code = request.GET.get("product", "")
    log = AdaptationLog.objects.filter(store=store).select_related("product")
    if product_code:
        log = log.filter(product__code=product_code)
    page = Paginator(log, 40).get_page(request.GET.get("page"))
    traffic, rep = dashboard.traffic_estimate(store)
    base_traffic = store.format_spec.traffic * store.district_spec.traffic
    context = {
        "traffic": traffic,
        "base_traffic": base_traffic,
        "reputation": rep,
        "rows": adaptation.overview(store),
        "page": page,
        "product_code": product_code,
        "products": Product.objects.filter(stage__lte=game.stage),
        "cfg": config,
    }
    return render(request, "game/adaptation.html", context)


@require_POST
@game_required
def adaptation_reset(request):
    game = request.game
    scope = request.POST.get("scope", "store")
    product = None
    store = request.store
    if scope == "product":
        product = get_object_or_404(Product, pk=request.POST.get("product"))
    elif scope == "all":
        store = None
    count = adaptation.reset(game, store=store, product=product)
    messages.success(request, f"Сброшено параметров: {count}. Проведённые операции не изменились.")
    return redirect("adaptation")


@require_POST
@game_required
def adaptation_pause(request):
    adaptation.set_paused(request.game, not request.game.adaptation_paused)
    return redirect("adaptation")
