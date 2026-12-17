# Публичная демо-версия: у каждого посетителя своя игра.
# Сборка и запуск:
#   docker build -t shop-tycoon .
#   docker run -d -p 8000:8000 -v shop-data:/data \
#     -e DJANGO_ALLOWED_HOSTS=example.com \
#     -e DJANGO_CSRF_TRUSTED_ORIGINS=https://example.com shop-tycoon
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_DEBUG=0 \
    SHOP_DB=/data/db.sqlite3 \
    SHOP_MULTIPLAYER=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn

COPY . .
# Ключ нужен только на время сборки статики; рабочий ключ создаётся в томе /data при первом запуске.
RUN DJANGO_SECRET_KEY=collectstatic-only python manage.py collectstatic --noinput

VOLUME /data
EXPOSE 8000
CMD ["sh", "-c", "python manage.py migrate --noinput && gunicorn shoptycoon.wsgi --bind 0.0.0.0:8000 --workers 2 --threads 4 --timeout 60"]
