"""Экран «Развитие»: этапы, условия перехода, открытие точек, сравнение точек."""

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .. import config
from ..services import dashboard, orders, progression, reports
from ..services.errors import GameError
from ..services.ledger import Ledger
from .common import form_int, form_money, game_required


def _store_cards(game):
    ledger = Ledger(game)
    cards = []
    for store in game.stores.all():
        week = reports.pnl(game, store, max(1, game.day - 7), game.day - 1)
        total = reports.pnl(game, store)
        traffic, rep = dashboard.traffic_estimate(store)
        cards.append(
            {
                "store": store,
                "week": week,
                "total": total,
                "traffic": traffic,
                "reputation": rep,
                "free": orders.free_cash(ledger, store),
                "satisfaction": progression.satisfaction(game, store),
            }
        )
    return cards


@game_required
def growth_page(request):
    game = request.game
    plan = progression.next_plan(game)
    cards = _store_cards(game)
    used = {c["store"].district for c in cards}
    districts = [
        {"spec": spec, "taken": next((c for c in cards if c["store"].district == code), None)}
        for code, spec in config.DISTRICTS.items()
    ]
    context = {
        "plan": plan,
        "cards": cards,
        "districts": districts,
        "free_districts": [d for code, d in config.DISTRICTS.items() if code not in used],
        "can_open": game.stage >= config.SHOP and len(cards) < config.MAX_STORES,
        "next_cost": progression.next_store_cost(game),
        # 5 дней расходов + первая закупка ≈ на 10 000 ₽
        "recommended_capital": 5 * config.FORMATS["shop"].daily_expenses + 10_000 * config.RUB,
        "stages": [(config.KIOSK, "🏪", "Ларёк"), (config.SHOP, "🏬", "Магазин"), (config.CHAIN, "🏙️", "Торговая сеть")],
        "cfg": config,
    }
    return render(request, "game/growth.html", context)


@require_POST
@game_required
def upgrade(request):
    try:
        progression.upgrade_to_shop(request.game)
        messages.success(request, "Ларёк стал магазином! Новые товары уже на складе (пока с нулевым остатком) — закупите их.")
    except GameError as exc:
        messages.error(request, str(exc))
    return redirect("growth")


@require_POST
@game_required
def open_store(request):
    try:
        store = progression.open_store(
            request.game,
            request.POST.get("district", ""),
            request.POST.get("name", ""),
            form_int(request.POST, "payer"),
            form_money(request.POST, "capital") if (request.POST.get("capital") or "").strip() else 0,
        )
        request.session["store_number"] = store.number
        messages.success(request, f"Открыта точка «{store.name}». Вы переключены на неё — закупите товар и настройте правила.")
    except GameError as exc:
        messages.error(request, str(exc))
    return redirect("growth")
