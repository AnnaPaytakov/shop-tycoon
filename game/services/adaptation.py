"""Адаптация спроса: пересчёт параметров по данным дня, сброс, пауза.

Параметры влияют только на будущие дни: проведённые операции хранят свои
суммы и не ссылаются на параметры, поэтому пересчёт и сброс журнал не меняют
(это проверяет тест). Формулы — в game/domain/adaptation.py.
"""

from __future__ import annotations

from django.db import transaction

from .. import config
from ..domain import adaptation as model
from ..domain.demand import buy_probability, expected_wants
from ..models import AdaptationLog, AdaptiveParam, Game, Product, StockItem, Store
from .events import emit
from .setup import offers_for

NOTABLE_POP_CHANGE = 0.03  # о каких изменениях рассказывать в итогах дня


def update_day(game: Game, day: int, signals: dict) -> list[str]:
    if game.adaptation_paused:
        return []
    params = list(AdaptiveParam.objects.filter(store__game=game).select_related("product", "store"))
    logs = []
    notable = []
    for param in params:
        sig = signals.get((param.store_id, param.product_id))
        if sig is None:
            continue
        signal = model.DaySignal(sig.wanted, sig.bought, sig.lost_stock, sig.lost_price, sig.price)
        before = model.Params(param.popularity, param.ref_price, param.forecast)
        after = model.update(before, signal, param.product.market_price)
        note = model.explain(param.product.name, signal, before, after)
        logs.append(
            AdaptationLog(
                game=game, store=param.store, product=param.product, day=day,
                wanted=sig.wanted, bought=sig.bought, lost_stock=sig.lost_stock, lost_price=sig.lost_price,
                satisfaction=model.satisfaction(signal), shelf_price=sig.price,
                pop_before=before.popularity, pop_after=after.popularity,
                ref_before=before.ref_price, ref_after=after.ref_price,
                fc_before=before.forecast, fc_after=after.forecast, note=note[:255],
            )
        )
        param.popularity, param.ref_price, param.forecast = after.popularity, after.ref_price, after.forecast
        param.updated_day = day
        change = after.popularity - before.popularity
        if abs(change) >= NOTABLE_POP_CHANGE * before.popularity:
            notable.append((abs(change), param, note))
    AdaptiveParam.objects.bulk_update(params, ["popularity", "ref_price", "forecast", "updated_day"])
    AdaptationLog.objects.bulk_create(logs, batch_size=500)
    notable.sort(key=lambda x: -x[0])
    notes = []
    multi = Store.objects.filter(game=game).count() > 1
    for _, param, note in notable[:3]:
        prefix = f"«{param.store.name}», " if multi else ""
        text = f"{param.product.emoji} {prefix}{note}"
        notes.append(text)
        emit(game, "adapt", "🧠", text, store=param.store, day=day)
    return notes


def reset(game: Game, store: Store | None = None, product: Product | None = None) -> int:
    """Возвращает параметры к начальным значениям и пишет об этом в лог."""
    with transaction.atomic():
        params = AdaptiveParam.objects.filter(store__game=game).select_related("product", "store")
        if store is not None:
            params = params.filter(store=store)
        if product is not None:
            params = params.filter(product=product)
        params = list(params)
        logs = []
        for p in params:
            logs.append(
                AdaptationLog(
                    game=game, store=p.store, product=p.product, day=game.day, kind=AdaptationLog.Kind.RESET,
                    pop_before=p.popularity, pop_after=p.popularity0, ref_before=p.ref_price, ref_after=p.ref_price0,
                    fc_before=p.forecast, fc_after=p.forecast0,
                    note=f"{p.product.name}: сброс к начальным значениям (популярность {p.popularity0:.2f}, "
                         f"привычная цена {p.ref_price0 / 100:.2f} ₽, прогноз {p.forecast0:.1f}).",
                )
            )
            p.popularity, p.ref_price, p.forecast = p.popularity0, p.ref_price0, p.forecast0
            p.updated_day = game.day
        AdaptiveParam.objects.bulk_update(params, ["popularity", "ref_price", "forecast", "updated_day"])
        AdaptationLog.objects.bulk_create(logs)
        what = product.name if product else (f"точка «{store.name}»" if store else "все точки")
        emit(game, "adapt", "↺", f"Сброс адаптации: {what}. Параметров возвращено к началу: {len(params)}. Журнал операций не меняется.", store=store)
    return len(params)


def set_paused(game: Game, paused: bool) -> None:
    game.adaptation_paused = paused
    game.save(update_fields=["adaptation_paused"])
    emit(game, "adapt", "⏸" if paused else "▶",
         "Адаптация на паузе: параметры спроса заморожены." if paused else "Адаптация снова работает.")


def overview(store: Store) -> list[dict]:
    """Строки экрана «Адаптация»: параметры сейчас и в начале, ожидаемый спрос."""
    items = list(StockItem.objects.filter(store=store, listed=True).select_related("product"))
    params = {p.product_id: p for p in AdaptiveParam.objects.filter(store=store)}
    now = expected_wants(store.format_spec, store.district_spec, offers_for(store, items, params))

    class Initial:
        def __init__(self, p):
            self.popularity, self.ref_price = p.popularity0, p.ref_price0

    base = expected_wants(
        store.format_spec, store.district_spec, offers_for(store, items, {k: Initial(v) for k, v in params.items()})
    )
    history = {}
    for log in AdaptationLog.objects.filter(store=store, kind=AdaptationLog.Kind.UPDATE).order_by("day").values("product_id", "pop_after", "fc_after", "wanted"):
        h = history.setdefault(log["product_id"], {"pop": [], "fc": [], "wanted": []})
        h["pop"].append(log["pop_after"])
        h["fc"].append(log["fc_after"])
        h["wanted"].append(log["wanted"])
    rows = []
    for item in items:
        p = params.get(item.product_id)
        if p is None:
            continue
        buy_now = buy_probability(item.price, p.ref_price, item.product.elasticity, 1.0)
        buy_base = buy_probability(item.price, p.ref_price0, item.product.elasticity, 1.0)
        rows.append(
            {
                "item": item,
                "product": item.product,
                "param": p,
                "wants_now": now.get(item.product_id, 0),
                "wants_base": base.get(item.product_id, 0),
                "sales_now": now.get(item.product_id, 0) * buy_now,
                "sales_base": base.get(item.product_id, 0) * buy_base,
                "buy_now": buy_now,
                "history": history.get(item.product_id, {"pop": [], "fc": [], "wanted": []}),
                "changed": (p.popularity, p.ref_price, p.forecast) != (p.popularity0, p.ref_price0, p.forecast0),
            }
        )
    return rows


BOUNDS = {
    "pop": (config.POP_MIN, config.POP_MAX),
    "ref": (config.REF_MIN, config.REF_MAX),
}
