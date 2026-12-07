#!/bin/bash
# Superset 실행. 터미널에서:  bash ~/airflow/stat-collect-pipeline/superset/run_superset.sh
# - 운영용 서버(gunicorn)로 이 맥북 안(127.0.0.1:8088)에만 띄운다. 외부 접속은 터널(deploy/open_external.sh)이 맡는다.
# - 켜져 있는 동안 맥이 잠들지 않게 한다(caffeinate). 창을 닫거나 Ctrl+C 를 누르면 꺼진다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
export SUPERSET_HOME="${SUPERSET_HOME:-$HOME/airflow/superset}"
export SUPERSET_CONFIG_PATH="$HERE/superset_config.py"
export FLASK_APP=superset
cd "$SUPERSET_HOME"
echo "Superset: http://127.0.0.1:8088  (끄려면 Ctrl+C)"
if [ -x .venv/bin/gunicorn ]; then
  exec caffeinate -i .venv/bin/gunicorn -w 2 -k gthread --threads 8 --timeout 120 \
    -b 127.0.0.1:8088 --access-logfile - "superset.app:create_app()"
else
  exec caffeinate -i .venv/bin/superset run -h 127.0.0.1 -p 8088 --with-threads
fi
