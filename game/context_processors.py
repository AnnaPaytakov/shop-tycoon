from django.utils.functional import SimpleLazyObject

from .services import checklist, dashboard


def hud(request):
    """Данные для шапки: касса точки, кошелёк владельца, итог вчерашнего дня."""
    game = getattr(request, "game", None)
    store = getattr(request, "store", None)
    if game is None or store is None:
        return {}
    store.refresh_from_db()
    game.refresh_from_db()

    def check():
        done, total = checklist.summary(game)
        return {"done": done, "total": total, "percent": round(100 * done / total)}

    # Считается только там, где шаблон к нему обращается (меню и карточка на главном экране).
    return {"hud": dashboard.hud(game, store), "game": game, "store": store, "check": SimpleLazyObject(check)}
