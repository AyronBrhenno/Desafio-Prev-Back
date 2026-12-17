#!/bin/bash
set -euo pipefail

superset db upgrade
superset fab create-admin --username tchapia_admin --firstname Gestor --lastname TchapIA \
  --email bi@demo.mtprev.example --password "$SUPERSET_ADMIN_PASSWORD"
superset init
exec gunicorn --bind 0.0.0.0:8088 --workers 2 --threads 4 --timeout 90 'superset.app:create_app()'
