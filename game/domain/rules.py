"""Расчёт правила «заказать при низком остатке» (без базы данных).

Условие: `остаток + в пути ≤ порог`. Учёт товара «в пути» не даёт заказать
дважды, пока первый заказ ещё едет.

Сколько заказать: до уровня «заказать до», но не меньше минимальной партии.

Режим «по прогнозу» берёт порог и уровень из прогноза спроса (параметр
адаптации), поэтому правило само подстраивается под продажи:
    порог = ⌈прогноз × (срок поставки + страховые дни)⌉
    уровень = ⌈прогноз × (срок поставки + дни покрытия)⌉
"""

import math


def levels(
    mode: str, threshold: int, target: int, forecast: float, lead_days: int, safety_days: int, cover_days: int
) -> tuple[int, int]:
    if mode == "forecast":
        th = math.ceil(max(forecast, 0) * (lead_days + safety_days))
        tg = math.ceil(max(forecast, 0) * (lead_days + cover_days))
        return th, max(tg, th + 1)
    return threshold, max(target, threshold + 1)


def order_qty(stock: int, on_order: int, threshold: int, target: int, min_batch: int) -> int:
    position = stock + on_order
    if position > threshold:
        return 0
    return max(target - position, min_batch, 1)
