from .services import dashboard


def hud(request):
    """Данные для шапки: касса точки, кошелёк владельца, итог вчерашнего дня."""
    game = getattr(request, "game", None)
    store = getattr(request, "store", None)
    if game is None or store is None:
        return {}
    store.refresh_from_db()
    game.refresh_from_db()
    return {"hud": dashboard.hud(game, store), "game": game, "store": store}
