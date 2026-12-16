"""Готовое сохранение для проверки: `python manage.py demo_game`.

Создаёт новую игру (текущее сохранение удаляется) и проходит её автоигроком:
правила автозаказа, апгрейд до магазина, открытие точек, вывод денег
владельцем. В конце печатает сводку и результат сверки."""

import time

from django.core.management.base import BaseCommand, CommandError

from game.money import fmt_money
from game.services import autoplay, reports
from game.services.reconcile import reconcile
from game.services.setup import new_game


class Command(BaseCommand):
    help = "Создать демонстрационное сохранение (удаляет текущую игру)"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=70)
        parser.add_argument("--seed", type=int, default=2026)

    def handle(self, *args, days, seed, **options):
        started = time.perf_counter()
        game = new_game(name="Демо-сеть", seed=seed, store_name="Ларёк у метро")
        autoplay.play(game, days, log=lambda text: self.stdout.write("  " + text))
        total = reports.pnl(game)
        owner = reports.owner_summary(game)
        self.stdout.write(
            f"Готово за {time.perf_counter() - started:.1f} с: день {game.day}, этап «{game.stage_name}», "
            f"точек {game.stores.count()}, операций {game.op_seq}.\n"
            f"  Выручка {fmt_money(total.revenue)}, результат {fmt_money(total.result)}, "
            f"инвестиции {fmt_money(total.capex)}, в кошельке владельца {fmt_money(owner['wallet'])}."
        )
        result = reconcile(game)
        if not result.ok:
            for problem in result.problems:
                self.stdout.write("  ✗ " + problem)
            raise CommandError("Сверка нашла расхождения")
        self.stdout.write(self.style.SUCCESS(f"Сверка: всё сходится ({len(result.checks)} проверок)."))
