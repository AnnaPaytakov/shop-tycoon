"""Настройки Django для игры «От ларька до сети».

По умолчанию — локальная игра на одного игрока: никаких внешних сервисов и
ключей, всё состояние в SQLite (db.sqlite3 рядом с manage.py). Публичная
демо-версия включается переменными окружения — см. docs/DEPLOY.md.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
DB_PATH = Path(os.environ.get("SHOP_DB", str(BASE_DIR / "db.sqlite3")))

# Ключ подписывает cookie и сессии. Локально — заведомо небезопасный ключ
# разработки. На сервере ключ берётся из DJANGO_SECRET_KEY, а если её нет —
# создаётся один раз и хранится в файле .secret_key рядом с базой, чтобы его
# не нужно было никуда вписывать вручную и он переживал перезапуски.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-insecure-key-change-me"
    else:
        import secrets

        key_file = Path(os.environ.get("DJANGO_SECRET_KEY_FILE", str(DB_PATH.parent / ".secret_key")))
        if not key_file.exists():
            key_file.parent.mkdir(parents=True, exist_ok=True)
            key_file.write_text(secrets.token_urlsafe(50), encoding="utf-8")
            key_file.chmod(0o600)
        SECRET_KEY = key_file.read_text(encoding="utf-8").strip()
        if not SECRET_KEY:
            raise ImproperlyConfigured(f"Пустой файл ключа {key_file}: удалите его, ключ создастся заново.")
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver").split(",")
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o]
if os.environ.get("DJANGO_HTTPS") == "1":  # сайт открывается только по HTTPS
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
if os.environ.get("DJANGO_BEHIND_HTTPS_PROXY") == "1":  # перед Django стоит nginx/Caddy с HTTPS
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Публичная демо-версия: у каждого посетителя своя игра (по сессии), старые
# игры удаляются, когда их больше SHOP_MAX_GAMES. Локально (по умолчанию) —
# одна игра на всех, её видят и браузер, и команды manage.py.
SHOP_MULTIPLAYER = os.environ.get("SHOP_MULTIPLAYER") == "1"
SHOP_MAX_GAMES = int(os.environ.get("SHOP_MAX_GAMES", "20"))

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_htmx",
    "game",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
]
if not DEBUG:
    # В продакшене статику отдаёт WhiteNoise прямо из Django (без отдельного nginx).
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")

ROOT_URLCONF = "shoptycoon.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "game.context_processors.hud",
            ],
        },
    },
]

WSGI_APPLICATION = "shoptycoon.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(DB_PATH),
        "OPTIONS": {
            # IMMEDIATE: транзакция сразу берёт блокировку на запись, поэтому
            # «прочитал остаток → проверил → записал» не пересекается с другим
            # запросом (двойной клик «Продать» не продаст лишнего).
            "transaction_mode": "IMMEDIATE",
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
            "timeout": 20,
        },
    }
}

LANGUAGE_CODE = "ru"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # В продакшене статика отдаётся из STATIC_ROOT с хэшами в именах (WhiteNoise).
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

SESSION_COOKIE_AGE = 60 * 60 * 24 * 30  # игра посетителя живёт в сессии 30 дней

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
