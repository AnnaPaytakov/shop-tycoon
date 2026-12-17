"""Общие помощники представлений: активная игра, выбранная точка, ответы HTMX."""

from __future__ import annotations

import json
from functools import wraps

from django.shortcuts import redirect, render

from ..models import Game, Store
from ..money import parse_rub
from ..services.errors import GameError
from ..services.setup import active_game, touch


def game_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        game = active_game(request)
        if game is None:
            if request.htmx:
                response = render(request, "game/partials/result.html", {"error": "Игра не найдена. Начните новую."})
                response["HX-Redirect"] = "/new/"
                return response
            return redirect("new_game")
        if request.session.get("game_id") != game.pk:
            request.session["game_id"] = game.pk
        touch(game)
        request.game = game
        request.store = current_store(request, game)
        return view(request, *args, **kwargs)

    return wrapper


def current_store(request, game: Game) -> Store:
    stores = list(game.stores.all())
    number = request.GET.get("store") or request.POST.get("store_number") or request.session.get("store_number")
    try:
        number = int(number)
    except (TypeError, ValueError):
        number = None
    store = next((s for s in stores if s.number == number), stores[0])
    request.session["store_number"] = store.number
    return store


def result_response(request, context: dict, *, changed: bool = False, status: int = 200):
    """Карточка результата действия. При успехе страница обновляет шапку,
    сцену и ленту событий (событие `state-changed`)."""
    response = render(request, "game/partials/result.html", context, status=status)
    if changed:
        response["HX-Trigger"] = json.dumps({"state-changed": True, "action-ok": True})
    return response


def error_response(request, error: Exception | str):
    return result_response(request, {"error": str(error)})


def form_int(data, key: str, default: int = 0) -> int:
    value = (data.get(key) or "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise GameError(f"Нужно целое число, а не «{value}».") from exc


def form_money(data, key: str) -> int:
    try:
        return parse_rub(data.get(key, ""))
    except ValueError as exc:
        raise GameError("Сумма указана неверно: нужно число рублей, например 1500 или 99,50.") from exc


def qty_items(data, prefix: str = "qty_") -> list[tuple[int, int]]:
    items = []
    for key in data:
        if key.startswith(prefix):
            qty = form_int(data, key)
            if qty:
                items.append((int(key[len(prefix):]), qty))
    return items
