"""Фильтры журнала операций и итоги по фильтру."""

from __future__ import annotations

from dataclasses import dataclass

from django.db.models import Count, Q, Sum

from ..models import Game, Operation, OpKind, Product, Source


@dataclass
class JournalFilter:
    store: str = ""  # номер точки или пусто
    kind: str = ""
    category: str = ""  # статья расхода или инвестиций (rent, salary, upgrade, open)
    source: str = ""
    product: str = ""  # код товара
    day_from: int | None = None
    day_to: int | None = None
    q: str = ""
    amount_min: int | None = None  # копейки
    amount_max: int | None = None

    @classmethod
    def from_params(cls, params) -> "JournalFilter":
        def int_or_none(key):
            value = (params.get(key) or "").strip()
            return int(value) if value.lstrip("-").isdigit() else None

        def rub_or_none(key):
            value = (params.get(key) or "").replace(" ", "").replace(",", ".").strip()
            try:
                return int(round(float(value) * 100)) if value else None
            except ValueError:
                return None

        kind = params.get("kind", "")
        source = params.get("source", "")
        return cls(
            store=(params.get("store_f") or "").strip(),
            kind=kind if kind in OpKind.values else "",
            category=(params.get("category") or "").strip(),
            source=source if source in Source.values else "",
            product=(params.get("product") or "").strip(),
            day_from=int_or_none("day_from"),
            day_to=int_or_none("day_to"),
            q=(params.get("q") or "").strip(),
            amount_min=rub_or_none("amount_min"),
            amount_max=rub_or_none("amount_max"),
        )

    @property
    def active(self) -> bool:
        return any(
            [self.store, self.kind, self.category, self.source, self.product, self.day_from, self.day_to, self.q,
             self.amount_min is not None, self.amount_max is not None]
        )


def filtered(game: Game, f: JournalFilter):
    qs = Operation.objects.filter(game=game)
    if f.store.isdigit():
        qs = qs.filter(store__number=int(f.store))
    if f.kind:
        qs = qs.filter(kind=f.kind)
    if f.category:
        qs = qs.filter(category=f.category)
    if f.source:
        qs = qs.filter(source=f.source)
    if f.product:
        qs = qs.filter(lines__product__code=f.product).distinct()
    if f.day_from is not None:
        qs = qs.filter(day__gte=f.day_from)
    if f.day_to is not None:
        qs = qs.filter(day__lte=f.day_to)
    if f.amount_min is not None:
        qs = qs.filter(amount__gte=f.amount_min)
    if f.amount_max is not None:
        qs = qs.filter(amount__lte=f.amount_max)
    if f.q:
        text = Q(description__icontains=f.q)
        # SQLite сравнивает без учёта регистра только латиницу, поэтому ищем
        # ещё и по варианту с заглавной буквы (для кириллицы).
        text |= Q(description__contains=f.q.capitalize()) | Q(description__contains=f.q.lower())
        if f.q.isdigit():
            text |= Q(seq=int(f.q))
        names = [p.pk for p in Product.objects.all() if f.q.lower() in p.name.lower()]
        if names:
            text |= Q(lines__product_id__in=names)
        qs = qs.filter(text).distinct()
    return qs


def totals(qs) -> dict:
    """Итоги по всему фильтру (не только по текущей странице)."""
    ids = qs.values("id")
    base = Operation.objects.filter(id__in=ids)
    agg = base.aggregate(
        n=Count("id"),
        cash=Sum("cash_delta"),
        revenue=Sum("amount", filter=Q(kind=OpKind.SALE)),
        cogs=Sum("cogs", filter=Q(kind=OpKind.SALE)),
        purchases=Sum("amount", filter=Q(kind=OpKind.DELIVERY)),
        expenses=Sum("amount", filter=Q(kind=OpKind.EXPENSE)),
        capex=Sum("amount", filter=Q(kind=OpKind.CAPEX)),
        withdrawals=Sum("amount", filter=Q(kind=OpKind.WITHDRAWAL)),
        investments=Sum("amount", filter=Q(kind=OpKind.INVESTMENT)),
    )
    result = {k: (v or 0) for k, v in agg.items()}
    result["result"] = result["revenue"] - result["cogs"] - result["expenses"]
    return result
