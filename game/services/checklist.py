"""Чек-лист «Как проверить задание»: шаги из раздела ТЗ «Как проверить».

Большинство пунктов отмечаются по данным игры (есть поставка, есть правило,
переход на этап). Пункты «посмотрел» — по флагам игры, которые ставят
экраны журнала, сверки и адаптации.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db.models import F

from .. import config
from ..models import AdaptationLog, AutomationRule, Game, Operation, OpKind, RuleExecution

BIG_FLOW = 1_000  # сколько операций считаем «большим набором»


@dataclass
class Step:
    key: str
    title: str
    how: str
    url_name: str
    done: bool
    detail: str = ""


def mark(game: Game, key: str) -> None:
    """Отметить, что игрок посмотрел экран (пишет в базу только один раз)."""
    flags = game.flags or {}
    if not flags.get(key):
        flags[key] = game.day
        game.flags = flags
        game.save(update_fields=["flags"])


def steps(game: Game) -> list[Step]:
    ops = Operation.objects.filter(game=game)
    flags = game.flags or {}
    rule_count = AutomationRule.objects.filter(game=game, archived=False).count()
    fired = RuleExecution.objects.filter(game=game).count()
    adapted = AdaptationLog.objects.filter(game=game, kind=AdaptationLog.Kind.UPDATE).exclude(pop_before=F("pop_after")).count()
    return [
        Step("delivery", "Принять поставку",
             "Точка → «Закупить» → оптовый рынок, количество, «Закупить». Касса уменьшится, склад вырастет.",
             "play", ops.filter(kind=OpKind.DELIVERY).exists()),
        Step("sale", "Провести продажу",
             "Точка → «Продать» (покупатель у прилавка) или «Открыть магазин» — продажи покупателям за день.",
             "play", ops.filter(kind=OpKind.SALE).exists()),
        Step("journal", "Проверить остатки и деньги",
             "Журнал: у каждой операции касса и остаток «было → стало», итоги по фильтру внизу.",
             "journal", bool(flags.get("journal"))),
        Step("withdraw", "Забрать часть денег себе",
             "Точка → «Деньги» → «Забрать». Кошелёк владельца растёт, результат магазина не меняется.",
             "play", ops.filter(kind=OpKind.WITHDRAWAL).exists()),
        Step("rule", "Настроить правило и увидеть срабатывание",
             "Автоматизация → «Правило на каждый товар», затем открыть день. Срабатывания — в логе и в журнале.",
             "rules", rule_count > 0 and fired > 0,
             f"правил: {rule_count}, срабатываний: {fired}"),
        Step("big", "Создать большой набор операций",
             f"Точка → «Перемотать 30 дней». Нужно не меньше {BIG_FLOW} операций.",
             "play", game.op_seq >= BIG_FLOW, f"операций: {game.op_seq}"),
        Step("reconcile", "Сверить итоги с журналом",
             "Сверка → «Проверить сейчас»: все проверки зелёные. В «Финансах» каждая сумма открывает журнал с тем же итогом.",
             "reconcile", bool(flags.get("reconcile_ok"))),
        Step("growth", "Показать развитие бизнеса",
             "Развитие: условия перехода с прогрессом, «что изменится», кнопка расширения.",
             "growth", game.stage >= config.SHOP, f"этап: {config.STAGE_NAMES[game.stage]}"),
        Step("adaptation", "Увидеть изменение поведения покупателей",
             "Адаптация: популярность, привычная цена и прогноз «было → сейчас» и причины каждого изменения.",
             "adaptation", bool(flags.get("adaptation")) and adapted > 0),
        Step("reset", "Сбросить параметры адаптации",
             "Адаптация → «Сбросить» у товара или точки. Параметры вернутся к началу, журнал не изменится.",
             "adaptation", AdaptationLog.objects.filter(game=game, kind=AdaptationLog.Kind.RESET).exists()),
    ]


def summary(game: Game) -> tuple[int, int]:
    items = steps(game)
    return sum(1 for s in items if s.done), len(items)
