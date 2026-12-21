#!/bin/sh
# Arranque del contenedor: aplica migraciones pendientes y levanta la API.
set -e
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="*"
