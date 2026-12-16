from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _sync_catalog(sender, **kwargs):
    from .services.catalog import sync_catalog

    sync_catalog()


class GameConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "game"
    verbose_name = "Игра"

    def ready(self):
        # Справочники товаров и поставщиков живут в config.py и попадают в
        # базу после каждой миграции (в том числе в тестовую базу).
        post_migrate.connect(_sync_catalog, sender=self)
