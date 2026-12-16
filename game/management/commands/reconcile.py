"""Сверка журнала с балансами и отчётами: `python manage.py reconcile`."""

from django.core.management.base import BaseCommand, CommandError

from game.services.reconcile import reconcile
from game.services.setup import active_game


class Command(BaseCommand):
    help = "Сверить кассы, склад, кошелёк и отчёты с журналом операций"

    def handle(self, *args, **options):
        game = active_game()
        if game is None:
            raise CommandError("Нет активной игры.")
        result = reconcile(game)
        self.stdout.write(f"Операций: {result.op_count}, строк: {result.line_count}")
        for check in result.checks:
            mark = "✓" if check.ok else "✗"
            self.stdout.write(f"{mark} {check.title} (проверено {check.checked})")
            for problem in check.problems:
                self.stdout.write(f"    {problem}")
        if not result.ok:
            raise CommandError("Найдены расхождения")
        self.stdout.write(self.style.SUCCESS("Всё сходится."))
