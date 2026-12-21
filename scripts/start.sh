#!/bin/sh
set -e
python manage.py migrate --noinput
# Create the first scrum master login once, from environment variables.
if [ -n "$DJANGO_SUPERUSER_USERNAME" ] && [ -n "$DJANGO_SUPERUSER_PASSWORD" ]; then
  python manage.py createsuperuser --noinput --email "${DJANGO_SUPERUSER_EMAIL:-admin@example.com}" 2>/dev/null || true
fi
# One worker process: the cache lives in memory and SQLite prefers a single writer.
exec gunicorn config.wsgi --bind 0.0.0.0:8000 --workers 1 --threads 4 --timeout 120
