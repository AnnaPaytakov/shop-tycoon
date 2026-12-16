"""Адаптация спроса: как покупатели «запоминают» точку (без базы данных).

Для каждой пары точка × товар три параметра. Вечером они пересчитываются
только по данным прошедшего дня и влияют только на будущие дни.

1. Популярность `w` (начало 1.00, границы 0.40…1.60).
   Сигнал — удовлетворённость `s = купили / хотели` (штуки).
   `w ← w × (1 + 0.10 × (s − 0.85))`
   Полки пустые или цена кусается → `s` низкая → товар реже хотят.
   Всё в наличии по нормальной цене → `s ≈ 0.92` → популярность медленно растёт.
   Если товар за день никто не хотел, популярность не меняется.

2. Привычная цена `r` (начало = рыночная цена, границы 0.8…1.3 рыночной).
   `r ← r + 0.05 × (цена на полке − r)` — только если покупатели видели цену
   (купили или отказались из-за цены). Покупатели привыкают к цене
   примерно за 2 недели; от привычной цены зависит доля отказов «дорого».

3. Прогноз спроса `F` (начало — ожидаемый спрос по базовым параметрам).
   `F ← F + 0.30 × (хотели − F)` — включая тех, кто ушёл без товара.
   Используют правила в режиме «по прогнозу» и подсказки «хватит на N дней».
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .. import config


@dataclass(frozen=True)
class Params:
    popularity: float
    ref_price: int
    forecast: float


@dataclass(frozen=True)
class DaySignal:
    wanted: int
    bought: int
    lost_stock: int
    lost_price: int
    price: int


def clamp(value, low, high):
    return max(low, min(high, value))


def satisfaction(signal: DaySignal) -> float | None:
    return signal.bought / signal.wanted if signal.wanted else None


def update(params: Params, signal: DaySignal, market_price: int) -> Params:
    popularity = params.popularity
    s = satisfaction(signal)
    if s is not None:
        popularity = clamp(popularity * (1 + config.POP_RATE * (s - config.SAT_TARGET)), config.POP_MIN, config.POP_MAX)

    ref = params.ref_price
    if signal.bought + signal.lost_price > 0:
        moved = ref + config.REF_RATE * (signal.price - ref)
        ref = int(math.floor(moved + 0.5))
        ref = int(clamp(ref, math.ceil(market_price * config.REF_MIN), math.floor(market_price * config.REF_MAX)))

    forecast = params.forecast + config.FC_ALPHA * (signal.wanted - params.forecast)
    return Params(round(popularity, 4), ref, round(max(forecast, 0.0), 3))


def explain(name: str, signal: DaySignal, before: Params, after: Params) -> str:
    """Человеческое объяснение: какие данные дня что изменили."""
    parts = []
    s = satisfaction(signal)
    if signal.wanted:
        reasons = []
        if signal.lost_stock:
            reasons.append(f"не было на полке {signal.lost_stock}")
        if signal.lost_price:
            reasons.append(f"дорого {signal.lost_price}")
        why = f" ({', '.join(reasons)})" if reasons else ""
        parts.append(f"хотели {signal.wanted}, купили {signal.bought}{why} → удовлетворённость {round(s * 100)}%")
    else:
        parts.append("за день товар никто не спросил")
    if after.popularity != before.popularity:
        parts.append(f"популярность {before.popularity:.2f} → {after.popularity:.2f}")
    if after.ref_price != before.ref_price:
        parts.append(f"привычная цена {before.ref_price / 100:.2f} → {after.ref_price / 100:.2f} ₽")
    parts.append(f"прогноз {before.forecast:.1f} → {after.forecast:.1f} шт./день")
    return f"{name}: " + "; ".join(parts) + "."
