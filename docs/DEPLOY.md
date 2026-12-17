# Выкладка публичной демо-версии

В публичном режиме (`SHOP_MULTIPLAYER=1`) у каждого посетителя своя игра: она привязана к его сессии в браузере. Кнопка «Посмотреть готовую сеть» на стартовом экране собирает демо-сеть примерно за 20 секунд. Когда игр становится больше `SHOP_MAX_GAMES`, самые давние удаляются: одна демо-игра занимает около 11 МБ.

Переменные окружения:

| Переменная | Значение | Зачем |
|---|---|---|
| `DJANGO_DEBUG` | `0` | режим продакшена |
| `DJANGO_SECRET_KEY` | длинная случайная строка | подпись cookie и сессий |
| `DJANGO_ALLOWED_HOSTS` | домен, например `user.pythonanywhere.com` | какие адреса обслуживать |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://` + домен | формы по HTTPS |
| `SHOP_MULTIPLAYER` | `1` | своя игра у каждого посетителя |
| `SHOP_MAX_GAMES` | `20` | сколько игр хранить одновременно |
| `SHOP_DB` | путь к файлу SQLite | где лежит база (по умолчанию рядом с `manage.py`) |
| `DJANGO_HTTPS` | `1` | cookie только по HTTPS (если сайт открывается по HTTPS) |
| `DJANGO_BEHIND_HTTPS_PROXY` | `1` | перед Django стоит nginx или Caddy с HTTPS |

Секретный ключ можно получить так:

```bash
python -c "import secrets; print(secrets.token_urlsafe(50))"
```

## Вариант 1. PythonAnywhere — бесплатно, без банковской карты

На бесплатном аккаунте: одно веб-приложение на адресе `<логин>.pythonanywhere.com` с HTTPS и 512 МБ диска. SQLite хранится на диске и не пропадает. Раз в месяц приложение нужно продлить кнопкой на вкладке Web.

1. Зарегистрируйтесь на [pythonanywhere.com](https://www.pythonanywhere.com/) (тариф Beginner).
2. Откройте Bash-консоль (вкладка Consoles) и выполните:

   ```bash
   git clone https://github.com/AnnaPaytakov/shop-tycoon.git
   cd shop-tycoon
   mkvirtualenv --python=python3.13 shop   # или самая новая доступная версия Python
   pip install -r requirements.txt
   DJANGO_SECRET_KEY=tmp python manage.py migrate
   DJANGO_DEBUG=0 DJANGO_SECRET_KEY=tmp python manage.py collectstatic --noinput
   ```

3. Вкладка Web → Add a new web app → Manual configuration → та же версия Python.
4. В поле Virtualenv укажите `/home/<логин>/.virtualenvs/shop`.
5. Откройте WSGI configuration file и замените его содержимое на:

   ```python
   import os
   import sys

   path = "/home/<логин>/shop-tycoon"
   if path not in sys.path:
       sys.path.insert(0, path)

   os.environ.update({
       "DJANGO_SETTINGS_MODULE": "shoptycoon.settings",
       "DJANGO_DEBUG": "0",
       "DJANGO_SECRET_KEY": "<секретный ключ>",
       "DJANGO_ALLOWED_HOSTS": "<логин>.pythonanywhere.com",
       "DJANGO_CSRF_TRUSTED_ORIGINS": "https://<логин>.pythonanywhere.com",
       "SHOP_MULTIPLAYER": "1",
       "SHOP_MAX_GAMES": "20",
       "DJANGO_HTTPS": "1",
   })

   from django.core.wsgi import get_wsgi_application
   application = get_wsgi_application()
   ```

6. Там же, в разделе Static files: URL `/static/` → каталог `/home/<логин>/shop-tycoon/staticfiles`.
7. Включите Force HTTPS и нажмите Reload. Игра откроется по адресу `https://<логин>.pythonanywhere.com/`.

Обновление после `git push`: в Bash-консоли `cd shop-tycoon && git pull && workon shop && pip install -r requirements.txt && DJANGO_SECRET_KEY=tmp python manage.py migrate && DJANGO_DEBUG=0 DJANGO_SECRET_KEY=tmp python manage.py collectstatic --noinput`, затем Reload на вкладке Web.

## Вариант 2. Любой VPS с Docker

```bash
git clone https://github.com/AnnaPaytakov/shop-tycoon.git && cd shop-tycoon
docker build -t shop-tycoon .
docker run -d --restart unless-stopped -p 8000:8000 -v shop-data:/data \
  -e DJANGO_SECRET_KEY='<секретный ключ>' \
  -e DJANGO_ALLOWED_HOSTS='<домен или IP>' \
  -e DJANGO_CSRF_TRUSTED_ORIGINS='https://<домен>' \
  -e DJANGO_HTTPS=1 -e DJANGO_BEHIND_HTTPS_PROXY=1 \
  shop-tycoon
```

Миграции применяются при старте контейнера, статику отдаёт WhiteNoise, база лежит в томе `shop-data`. HTTPS даёт nginx или Caddy перед контейнером; без них уберите две последние переменные и открывайте сайт по `http://<IP>:8000`.

## Вариант 3. VPS без Docker

То же, что в варианте 2, но вручную:

1. Создайте виртуальное окружение и установите зависимости: `pip install -r requirements.txt gunicorn`.
2. Выполните `migrate` и `collectstatic` с переменными из таблицы выше.
3. Запустите приложение сервисом systemd: `gunicorn shoptycoon.wsgi --bind 127.0.0.1:8000 --workers 2 --threads 4`.
4. Настройте nginx: проксирование на `127.0.0.1:8000` и сертификат от Certbot.
