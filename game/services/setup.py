"""Создание и удаление игры, ассортимент точек."""

from __future__ import annotations

import random
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .. import config
from ..domain.demand import Offer, expected_wants
from ..models import (
    AdaptationLog,
    AdaptiveParam,
    AutomationRule,
    CustomerVisit,
    Game,
    GameEvent,
    Operation,
    OperationLine,
    Product,
    PurchaseOrder,
    PurchaseOrderLine,
    RuleExecution,
    StockItem,
    Store,
)
from .events import emit
from .ledger import Ledger


def active_game(request=None) -> Game | None:
    """Игра текущего посетителя.

    Без запроса (команды manage.py) — последняя игра. С запросом — игра из
    сессии; если её нет, то локально берётся последняя игра (её могла создать
    команда `demo_game`), а в публичном режиме (SHOP_MULTIPLAYER) — никакая:
    посетитель начинает свою."""
    if request is not None:
        game_id = request.session.get("game_id")
        if game_id:
            game = Game.objects.filter(pk=game_id, is_active=True).first()
            if game is not None:
                return game
        if settings.SHOP_MULTIPLAYER:
            return None
    return Game.objects.filter(is_active=True).order_by("-id").first()


def touch(game: Game) -> None:
    """Отметить визит (для очистки старых игр); пишет в базу не чаще раза в 10 минут."""
    now = timezone.now()
    if game.last_seen is None or now - game.last_seen > timedelta(minutes=10):
        Game.objects.filter(pk=game.pk).update(last_seen=now)
        game.last_seen = now


def prune_games(keep: int) -> int:
    """Удалить самые давние игры, чтобы их осталось не больше `keep`."""
    old = list(Game.objects.order_by("-last_seen", "-id").values_list("pk", flat=True)[keep:])
    for game in Game.objects.filter(pk__in=old):
        delete_game(game)
    return len(old)


def delete_game(game: Game) -> None:
    """Удаляет сохранение целиком. Порядок важен: сначала то, что ссылается."""
    CustomerVisit.objects.filter(store__game=game).delete()
    RuleExecution.objects.filter(game=game).delete()
    AdaptationLog.objects.filter(game=game).delete()
    GameEvent.objects.filter(game=game).delete()
    OperationLine.objects.filter(operation__game=game).delete()
    Operation.objects.filter(game=game).delete()
    PurchaseOrderLine.objects.filter(order__game=game).delete()
    PurchaseOrder.objects.filter(game=game).delete()
    AutomationRule.objects.filter(game=game).delete()
    AdaptiveParam.objects.filter(store__game=game).delete()
    StockItem.objects.filter(store__game=game).delete()
    Store.objects.filter(game=game).delete()
    game.delete()


def new_game(
    name: str = "Мой бизнес",
    seed: int | None = None,
    store_name: str | None = None,
    replace: Game | None = None,
) -> Game:
    """Новая игра: ларёк у метро, стартовый капитал, пустые полки.

    Локально текущее сохранение удаляется целиком. В публичном режиме
    удаляется только прежняя игра этого посетителя (`replace`), а самые
    давние чужие игры — когда их становится больше SHOP_MAX_GAMES."""
    with transaction.atomic():
        if settings.SHOP_MULTIPLAYER:
            if replace is not None:
                delete_game(replace)
            prune_games(max(settings.SHOP_MAX_GAMES - 1, 0))
        else:
            for old in Game.objects.all():
                delete_game(old)
        if seed is None:
            seed = random.SystemRandom().randrange(1, 10**9)
        game = Game.objects.create(name=name.strip() or "Мой бизнес", seed=seed, last_seen=timezone.now())
        store = Store.objects.create(
            game=game,
            number=1,
            name=(store_name or "").strip() or "Ларёк у метро",
            district=config.START_DISTRICT,
            fmt="kiosk",
            opened_day=1,
        )
        ensure_assortment(store, config.KIOSK)
        ledger = Ledger(game)
        ledger.capital(
            store,
            config.START_CAPITAL,
            "Стартовый капитал: личные сбережения, вложенные в ларёк",
        )
        ledger.flush()
        emit(
            game, "start", "🎉",
            f"Открыт «{store.name}». В кассе {config.START_CAPITAL // config.RUB:,} ₽ — закупите товар и откройте день.".replace(",", " "),
            store=store,
        )
    return game


def offers_for(store: Store, items: list[StockItem], params: dict[int, AdaptiveParam]) -> list[Offer]:
    offers = []
    for item in items:
        param = params.get(item.product_id)
        offers.append(
            Offer(
                product_id=item.product_id,
                category=item.product.category,
                appeal=item.product.appeal,
                elasticity=item.product.elasticity,
                popularity=param.popularity if param else config.POP_INITIAL,
                price=item.price,
                ref_price=param.ref_price if param else item.product.market_price,
            )
        )
    return offers


def ensure_assortment(store: Store, stage: int) -> list[Product]:
    """Добавляет в точку все товары, доступные на этапе, и их параметры спроса."""
    existing = set(StockItem.objects.filter(store=store).values_list("product_id", flat=True))
    new_products = [p for p in Product.objects.filter(stage__lte=stage) if p.pk not in existing]
    if not new_products:
        return []
    StockItem.objects.bulk_create(
        [StockItem(store=store, product=p, price=p.market_price) for p in new_products]
    )
    items = list(StockItem.objects.filter(store=store).select_related("product"))
    params = {p.product_id: p for p in AdaptiveParam.objects.filter(store=store)}
    wants = expected_wants(store.format_spec, store.district_spec, offers_for(store, items, params))
    AdaptiveParam.objects.bulk_create(
        [
            AdaptiveParam(
                store=store,
                product=p,
                popularity=config.POP_INITIAL,
                ref_price=p.market_price,
                forecast=round(wants[p.pk], 3),
                popularity0=config.POP_INITIAL,
                ref_price0=p.market_price,
                forecast0=round(wants[p.pk], 3),
                updated_day=store.game.day,
            )
            for p in new_products
        ]
    )
    return new_products
