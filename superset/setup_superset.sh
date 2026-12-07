#!/bin/bash
# Superset 설치 (처음 한 번). 터미널에서:  bash ~/airflow/stat-collect-pipeline/superset/setup_superset.sh
#
# - Airflow와 섞이지 않게 별도 가상환경(~/airflow/superset/.venv)에 설치한다.
# - Superset 6.1.0을 그 릴리스의 고정 의존성(constraints)과 함께 설치한다.
#   (그냥 pip install 하면 설치는 되지만 로그인 화면 오류 등이 나는 사례가 보고되어 있음)
# - 중간에 관리자 계정 정보를 묻는다.
set -euo pipefail

SUPERSET_VERSION="6.1.0"
HERE="$(cd "$(dirname "$0")" && pwd)"            # .../stat-collect-pipeline/superset
PROJECT="$(dirname "$HERE")"                      # .../stat-collect-pipeline
export SUPERSET_HOME="${SUPERSET_HOME:-$HOME/airflow/superset}"
export SUPERSET_CONFIG_PATH="$HERE/superset_config.py"
export FLASK_APP=superset

mkdir -p "$SUPERSET_HOME"
cd "$SUPERSET_HOME"

echo "▶ 1/6 가상환경 만들기 ($SUPERSET_HOME/.venv)"
if [ ! -x .venv/bin/python ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.11 .venv
  else
    python3 -m venv .venv
  fi
fi

echo "▶ 2/6 Superset $SUPERSET_VERSION 설치 (몇 분 걸립니다)"
curl -fsSL -o base.txt "https://raw.githubusercontent.com/apache/superset/${SUPERSET_VERSION}/requirements/base.txt"
grep -v '^-e ' base.txt > constraints.txt
if command -v uv >/dev/null 2>&1; then
  uv pip install --python .venv/bin/python "apache-superset==${SUPERSET_VERSION}" rich -c constraints.txt
else
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install "apache-superset==${SUPERSET_VERSION}" rich -c constraints.txt
fi

echo "▶ 3/6 비밀키 만들기"
if [ ! -f secret_key ]; then
  openssl rand -base64 42 > secret_key
  chmod 600 secret_key
  echo "  $SUPERSET_HOME/secret_key 를 만들었습니다. 잃어버리지 않게 백업해 두세요."
fi

echo "▶ 4/6 Superset 기록 DB 준비"
.venv/bin/superset db upgrade

if [ ! -f .admin_created ]; then
  echo "▶ 5/6 관리자 계정 만들기 (아이디·이름·메일·비밀번호를 입력하세요)"
  .venv/bin/superset fab create-admin && touch .admin_created
else
  echo "▶ 5/6 관리자 계정은 이미 있습니다"
fi
.venv/bin/superset init

echo "▶ 6/6 통계수집 DB 연결 등록"
DB_FILE="$PROJECT/data/statpipe.db"
# 적재 DB와 조회용 뷰를 최신으로 맞춘다(아직 한 번도 실행 안 했어도 빈 DB가 만들어짐)
(cd "$PROJECT" && "$SUPERSET_HOME/.venv/bin/python" -m statpipe init-db)
if .venv/bin/superset set-database-uri -d "통계수집" -u "sqlite:///$DB_FILE"; then
  echo "  '통계수집' 연결을 등록했습니다."
else
  echo "  자동 등록에 실패했습니다. Superset 화면 → 설정 → 데이터베이스 연결 → + 데이터베이스 → SQLite 에서"
  echo "  SQLAlchemy URI 에  sqlite:///$DB_FILE  를 넣어 직접 등록하세요."
fi

echo ""
echo "✅ 설치 완료. 실행:  bash $HERE/run_superset.sh   → http://127.0.0.1:8088"
