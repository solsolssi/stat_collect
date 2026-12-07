#!/bin/bash
# 현황·자료 제출 웹페이지 실행 (이 맥북 안 127.0.0.1:8050). 외부 접속은 터널(open_external.sh)이 맡는다.
# 켜져 있는 동안 맥이 잠들지 않게 한다. 창을 닫거나 Ctrl+C 를 누르면 꺼진다.
set -euo pipefail
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${STATPIPE_PYTHON:-$HOME/airflow/.venv/bin/python}"
source "$PROJECT/deploy/smtp_password.sh"   # 현황 화면의 독촉 메일 버튼용
cd "$PROJECT"
exec caffeinate -i "$PY" -m statpipe web --host 127.0.0.1 --port 8050
