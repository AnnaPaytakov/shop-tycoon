"""Модель спроса покупателей (без базы данных).

Как покупатель ведёт себя в точке:
1. Число покупателей за день — случайное (Пуассон) со средним
   «трафик формата × коэффициент района × репутация точки».
   Репутация — средняя популярность товаров (с весом привлекательности):
   если полки часто пустые, люди перестают заходить вообще.
2. Тип покупателя (студент, пенсионер, ...) выбирается по долям района.
3. Покупатель хочет 1–3 разных товара. Шанс выбрать товар пропорционален
   `привлекательность товара × интерес типа к категории × популярность`.
   Популярность — параметр адаптации.
4. У полки: товара нет → уходит без него. Товар есть → покупает с
   вероятностью `BASE_CONVERSION × (цена / привычная цена) ^ −(эластичность × чувствительность)`
   (не больше 100%). Привычная цена — тоже параметр адаптации.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .. import config


@dataclass(frozen=True)
class Offer:
    """Что видит модель спроса про один товар в точке."""

    product_id: int
    category: str
    appeal: float
    elasticity: float
    popularity: float
    price: int
    ref_price: int


def poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    if lam < 30:
        limit = math.exp(-lam)
        k, p = 0, 1.0
        while True:
            p *= rng.random()
            if p <= limit:
                return k
            k += 1
    return max(0, round(rng.gauss(lam, math.sqrt(lam))))


def reputation(offers: list[Offer]) -> float:
    """Репутация точки: средняя популярность товаров с весом привлекательности."""
    total = sum(o.appeal for o in offers)
    if not total:
        return 1.0
    return sum(o.appeal * o.popularity for o in offers) / total


def daily_traffic(fmt: config.FormatSpec, district: config.DistrictSpec, rep: float = 1.0) -> float:
    return fmt.traffic * district.traffic * rep


def pick_persona(rng: random.Random, district: config.DistrictSpec) -> config.PersonaSpec:
    codes = list(district.personas)
    weights = [district.personas[c] for c in codes]
    return config.PERSONAS[rng.choices(codes, weights=weights)[0]]


def wish_weight(offer: Offer, persona: config.PersonaSpec) -> float:
    return offer.appeal * persona.affinity.get(offer.category, 1.0) * offer.popularity


def pick_wishes(rng: random.Random, persona: config.PersonaSpec, offers: list[Offer]) -> list[tuple[Offer, int]]:
    """Какие товары (и сколько штук) хочет покупатель."""
    pool = [(o, wish_weight(o, persona)) for o in offers]
    pool = [(o, w) for o, w in pool if w > 0]
    k = min(rng.randint(*persona.basket), len(pool))
    chosen = []
    for _ in range(k):
        total = sum(w for _, w in pool)
        r = rng.random() * total
        acc = 0.0
        for i, (offer, w) in enumerate(pool):
            acc += w
            if r <= acc:
                break
        offer, _ = pool.pop(i)
        qty = 2 if rng.random() < config.DOUBLE_QTY_CHANCE else 1
        chosen.append((offer, qty))
    return chosen


def buy_probability(price: int, ref_price: int, elasticity: float, sensitivity: float) -> float:
    ratio = price / max(ref_price, 1)
    p = config.BASE_CONVERSION * ratio ** (-elasticity * sensitivity)
    return max(0.0, min(1.0, p))


def expected_wants(
    fmt: config.FormatSpec, district: config.DistrictSpec, offers: list[Offer]
) -> dict[int, float]:
    """Сколько штук каждого товара в среднем захотят купить за день.

    Используется как начальный прогноз и для подсказки «ожидаемый спрос»."""
    traffic = daily_traffic(fmt, district, reputation(offers))
    avg_qty = 1 + config.DOUBLE_QTY_CHANCE
    result = {o.product_id: 0.0 for o in offers}
    if not offers:
        return result
    for code, share in district.personas.items():
        persona = config.PERSONAS[code]
        weights = {o.product_id: wish_weight(o, persona) for o in offers}
        total = sum(weights.values())
        if total <= 0:
            continue
        k_avg = min(sum(persona.basket) / 2, len(offers))
        for product_id, w in weights.items():
            chance = min(1.0, k_avg * w / total)
            result[product_id] += traffic * share * chance * avg_qty
    return result
