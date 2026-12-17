from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from ..models import Product
from ..services import dashboard
from ..services.setup import active_game, new_game
from .common import game_required


def home(request):
    return redirect("play" if active_game() else "new_game")


@require_http_methods(["GET", "POST"])
def new_game_view(request):
    if request.method == "POST":
        seed_raw = (request.POST.get("seed") or "").strip()
        seed = int(seed_raw) if seed_raw.isdigit() else None
        new_game(
            name=request.POST.get("name") or "Мой бизнес",
            seed=seed,
            store_name=request.POST.get("store_name") or None,
        )
        request.session["store_number"] = 1
        return redirect("play")
    return render(request, "game/new_game.html", {"existing": active_game()})


def _scene_context(request):
    game, store = request.game, request.store
    products = list(Product.objects.filter(stage__lte=game.stage))
    suppliers = dashboard.suppliers_for(game)
    costs = {
        p.pk: {s["supplier"].pk: s["supplier"].unit_cost(p) for s in suppliers} for p in products
    }
    return {
        **dashboard.scene(game, store),
        "suppliers": suppliers,
        "costs": costs,
        "events": dashboard.events(game, 25),
    }


@game_required
def play(request):
    return render(request, "game/play.html", _scene_context(request))


@game_required
def scene(request):
    return render(request, "game/partials/scene.html", _scene_context(request))


@game_required
def panels(request):
    return render(request, "game/partials/panels.html", _scene_context(request))


@game_required
def hud(request):
    return render(request, "game/partials/hud.html")


@game_required
def feed(request):
    return render(request, "game/partials/feed.html", {"events": dashboard.events(request.game, 25)})


@game_required
def daybar(request):
    return render(request, "game/partials/daybar.html")


@game_required
def check_card(request):
    return render(request, "game/partials/check_card.html")
