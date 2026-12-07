#!/bin/bash
# 키체인 비밀번호로 시험 메일을 보낸다. 받는 주소를 바꾸려면: deploy/test_mail.sh --to 주소
set -euo pipefail
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${STATPIPE_PYTHON:-$HOME/airflow/.venv/bin/python}"
source "$PROJECT/deploy/smtp_password.sh"
cd "$PROJECT"
exec "$PY" -m statpipe test-mail "$@"
