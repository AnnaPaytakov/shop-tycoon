"""Действия игрока (POST, HTMX). Ответ — карточка «что изменилось»."""

from django.views.decorators.http import require_POST

from ..money import fmt_money
from ..services import actions
from ..services.errors import GameError
from .common import error_response, form_int, form_money, game_required, qty_items, result_response


@require_POST
@game_required
def buy(request):
    try:
        items = qty_items(request.POST)
        supplier_id = form_int(request.POST, "supplier")
        if not items:
            raise GameError("Укажите количество хотя бы у одного товара.")
        result = actions.buy(request.game, request.store.pk, supplier_id, items)
    except GameError as exc:
        return error_response(request, exc)
    return result_response(request, {"result": result}, changed=True)


@require_POST
@game_required
def sell(request):
    try:
        items = qty_items(request.POST)
        if not items:
            raise GameError("Укажите, сколько штук продать.")
        result = actions.sell(request.game, request.store.pk, items)
    except GameError as exc:
        return error_response(request, exc)
    return result_response(request, {"result": result}, changed=True)


@require_POST
@game_required
def withdraw(request):
    try:
        result = actions.withdraw(request.game, request.store.pk, form_money(request.POST, "amount"))
    except GameError as exc:
        return error_response(request, exc)
    return result_response(request, {"result": result}, changed=True)


@require_POST
@game_required
def invest(request):
    try:
        result = actions.invest(request.game, request.store.pk, form_money(request.POST, "amount"))
    except GameError as exc:
        return error_response(request, exc)
    return result_response(request, {"result": result}, changed=True)


@require_POST
@game_required
def transfer(request):
    try:
        result = actions.transfer(
            request.game,
            form_int(request.POST, "from_store"),
            form_int(request.POST, "to_store"),
            form_money(request.POST, "amount"),
        )
    except GameError as exc:
        return error_response(request, exc)
    return result_response(request, {"result": result}, changed=True)


@require_POST
@game_required
def set_price(request):
    try:
        product_id = form_int(request.POST, "product")
        item = actions.set_price(request.game, request.store.pk, product_id, form_money(request.POST, "price"))
    except GameError as exc:
        return error_response(request, exc)
    return result_response(
        request,
        {"message": f"Новая цена «{item.product.name}»: {fmt_money(item.price)}. Она действует для следующих продаж; прошлые продажи не меняются."},
        changed=True,
    )


@require_POST
@game_required
def cancel_order(request, order_id: int):
    try:
        order = actions.cancel_order(request.game, order_id)
    except GameError as exc:
        return error_response(request, exc)
    return result_response(request, {"message": f"Заказ №{order.pk} отменён, отложенные деньги снова свободны."}, changed=True)
