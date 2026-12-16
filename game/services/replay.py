"""Данные для анимации дня: повтор реальных визитов покупателей из базы."""

from __future__ import annotations

from .. import config
from ..models import CustomerVisit, Game, Product, Store

MAX_ANIMATED = 40  # больше покупателей анимировать нет смысла — остальные показываются числом


def replay_data(game: Game, store: Store, day: int) -> dict:
    visits = list(
        CustomerVisit.objects.filter(store=store, day=day).select_related("operation").order_by("n")
    )
    products = {p.pk: p for p in Product.objects.all()}
    step = -(-len(visits) // MAX_ANIMATED) if len(visits) > MAX_ANIMATED else 1  # деление с округлением вверх
    shown = visits[::step]
    items = []
    for v in shown:
        persona = config.PERSONAS.get(v.persona)
        wishes = []
        for w in v.wishes:
            p = products.get(w["p"])
            wishes.append({"pid": w["p"], "emoji": p.emoji if p else "?", "name": p.name if p else "", "q": w["q"], "b": w["b"], "o": w["o"]})
        op = v.operation
        items.append(
            {
                "persona": persona.emoji if persona else "🙂",
                "who": persona.name if persona else "",
                "wishes": wishes,
                "spent": v.spent,
                "cash_after": op.cash_after if op else None,
            }
        )
    return {
        "store": store.pk,
        "day": day,
        "total": len(visits),
        "shown": len(items),
        "visits": items,
    }
