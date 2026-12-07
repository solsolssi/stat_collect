"""Superset 설정 (통계수집·검수 대시보드용).

setup_superset.sh / run_superset.sh 가 SUPERSET_CONFIG_PATH 로 이 파일을 지정한다.
Superset 자체 기록(차트·대시보드·사용자)은 SUPERSET_HOME/superset.db 에 저장된다.
"""

import os
from pathlib import Path

SUPERSET_HOME = Path(os.environ.get("SUPERSET_HOME", Path.home() / "airflow" / "superset"))

# 비밀키: 설치 스크립트가 만든 파일에서 읽는다. 잃어버리면 저장된 DB 연결 정보를 못 쓰게 되므로 백업해 둘 것.
SECRET_KEY = os.environ.get("SUPERSET_SECRET_KEY") or (SUPERSET_HOME / "secret_key").read_text().strip()

SQLALCHEMY_DATABASE_URI = f"sqlite:///{SUPERSET_HOME / 'superset.db'}?check_same_thread=false"

# 통계수집 프로그램의 적재 DB가 SQLite 파일이므로 SQLite 연결을 허용한다(기본값은 보안상 차단).
# 이 PC 안에서만(127.0.0.1) 띄우는 전제다. 운영 DB를 PostgreSQL로 옮기면 False → True 로 되돌릴 것.
PREVENT_UNSAFE_DB_CONNECTIONS = False

# 한국어 화면 (번역이 없는 문구는 영어로 나온다)
BABEL_DEFAULT_LOCALE = "ko"
LANGUAGES = {
    "ko": {"flag": "kr", "name": "Korean"},
    "en": {"flag": "us", "name": "English"},
}

ROW_LIMIT = 50000

# ---- 외부 공개(Tailscale Funnel 등 터널) 대비 보안 설정 ----------------------------
from datetime import timedelta  # noqa: E402

ENABLE_PROXY_FIX = True                 # 터널(역방향 프록시) 뒤에서 https 주소를 올바르게 인식
AUTH_USER_REGISTRATION = False          # 스스로 가입 금지: 계정은 관리자가 만든다
AUTH_RATE_LIMITED = True                # 로그인 시도 횟수 제한(비밀번호 대입 방지)
AUTH_RATE_LIMIT = "5 per 40 second"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
FAB_ADD_SECURITY_API = True             # 보기 전용 권한을 API로 설정하기 위해 사용
