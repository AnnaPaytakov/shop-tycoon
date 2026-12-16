"""Прогон игры на N дней без браузера: `python manage.py simulate --days 30`.

Использует те же сервисы, что и кнопки в игре. После прогона печатает
сводку и результат сверки журнала."""

import time

from django.core.management.base import BaseCommand, CommandError

from game.services import reports, simulation
from game.services.reconcile import reconcile
from game.services.setup import active_game, new_game


class Command(BaseCommand):
    help = "Прогнать N игровых дней (и при желании начать новую игру)"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, required=True)
        parser.add_argument("--new", action="store_true", help="начать новую игру (текущее сохранение удаляется)")
        parser.add_argument("--seed", type=int, default=None)
        parser.add_argument("--auto-rules", action="store_true", help="создать правила автозаказа на все товары")
        parser.add_argument("--no-check", action="store_true", help="не запускать сверку в конце")

    def handle(self, *args, days, new, seed, auto_rules, no_check, **options):
        game = new_game(name="Симуляция", seed=seed) if new else active_game()
        if game is None:
            raise CommandError("Нет активной игры. Запустите с --new.")
        if auto_rules:
            from game.services.automation import create_default_rules

            created = create_default_rules(game)
            self.stdout.write(f"Создано правил: {created}")
        start_day, ops_before = game.day, game.op_seq
        started = time.perf_counter()
        for i in range(days):
            simulation.advance_day(game)
            if (i + 1) % 10 == 0:
                self.stdout.write(f"  день {start_day + i}: готово")
        elapsed = time.perf_counter() - started
        game.refresh_from_db()
        period = reports.pnl(game, None, start_day, game.day - 1)
        self.stdout.write(
            f"Дни {start_day}–{game.day - 1}: операций +{game.op_seq - ops_before}, "
            f"выручка {period.revenue / 100:.2f} ₽, результат {period.result / 100:.2f} ₽, "
            f"за {elapsed:.1f} с"
        )
        if not no_check:
            result = reconcile(game)
            for check in result.checks:
                mark = "✓" if check.ok else "✗"
                self.stdout.write(f"  {mark} {check.title} (проверено {check.checked})")
                for problem in check.problems:
                    self.stdout.write(f"      {problem}")
            if not result.ok:
                raise CommandError("Сверка нашла расхождения")
