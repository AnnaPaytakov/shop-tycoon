from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from .. import config

from ..models import Product
from ..services import dashboard
from ..services.setup import active_game, new_game
from .common import form_int, game_required


def home(request):
    return redirect("play" if active_game(request) else "new_game")


@require_http_methods(["GET", "POST"])
def new_game_view(request):
    if request.method == "POST":
        seed_raw = (request.POST.get("seed") or "").strip()
        seed = int(seed_raw) if seed_raw.isdigit() else None
        game = new_game(
            name=request.POST.get("name") or "Мой бизнес",
            seed=seed,
            store_name=request.POST.get("store_name") or None,
            replace=active_game(request),
        )
        request.session["game_id"] = game.pk
        request.session["store_number"] = 1
        return redirect("play")
    return render(request, "game/new_game.html", {"existing": active_game(request), "demo_days": config.DEMO_DAYS})


@require_POST
def demo_start(request):
    """Готовая сеть: новая игра, которую автоигрок проходит кусками по 5 дней."""
    game = new_game(name="Демо-сеть", seed=config.DEMO_SEED, store_name="Ларёк у метро", replace=active_game(request))
    request.session["game_id"] = game.pk
    request.session["store_number"] = 1
    return render(request, "game/demo_build.html", {"total": config.DEMO_DAYS, "done": 0, "percent": 0})


@require_POST
@game_required
def demo_build(request):
    from ..services import autoplay

    total = max(1, min(form_int(request.POST, "total", config.DEMO_DAYS), config.FAST_FORWARD_MAX))
    done = max(0, form_int(request.POST, "done", 0))
    chunk = min(config.FAST_FORWARD_CHUNK, total - done)
    autoplay.play(request.game, chunk)
    done += chunk
    if done >= total:
        response = render(request, "game/partials/result.html", {"message": "Демо-сеть готова"})
        response["HX-Redirect"] = "/play/"
        return response
    context = {"total": total, "done": done, "percent": round(100 * done / total)}
    return render(request, "game/partials/demo_progress.html", context)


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
