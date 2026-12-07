#!/bin/bash
# Airflow 실행 (관리자 전용, 이 맥북 안 http://127.0.0.1:8080).
# 메일 앱 비밀번호를 키체인에서 읽어 넣은 뒤 airflow standalone 을 띄운다.
# 켜져 있는 동안 맥이 잠들지 않게 한다(새벽 2시 실행용). 창을 닫거나 Ctrl+C 를 누르면 꺼진다.
set -euo pipefail
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
export AIRFLOW_HOME="${AIRFLOW_HOME:-$HOME/airflow}"
export STATPIPE_HOME="${STATPIPE_HOME:-$PROJECT}"
AIRFLOW_BIN="${AIRFLOW_BIN:-$AIRFLOW_HOME/.venv/bin/airflow}"
# standalone 은 scheduler·api-server 등을 'airflow' 이름으로 다시 띄우므로 가상환경 bin 을 PATH 앞에 둔다.
export PATH="$(dirname "$AIRFLOW_BIN"):$PATH"
source "$PROJECT/deploy/smtp_password.sh"
cd "$AIRFLOW_HOME"
exec caffeinate -i "$AIRFLOW_BIN" standalone
