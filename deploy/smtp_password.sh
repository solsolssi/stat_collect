#!/bin/bash
# 메일(SMTP) 앱 비밀번호를 맥 키체인에서 읽어 STATPIPE_SMTP_PASSWORD 로 내보낸다.
# 다른 스크립트가 `source` 해서 쓴다. 비밀번호는 파일에 남지 않는다.
#
# 처음 한 번 키체인에 넣기 (비밀번호 입력창이 뜬다, 바꿀 때도 같은 명령):
#   security add-generic-password -U -s statpipe-smtp -a solsolssi@naver.com -w
STATPIPE_SMTP_SERVICE="${STATPIPE_SMTP_SERVICE:-statpipe-smtp}"
STATPIPE_SMTP_ACCOUNT="${STATPIPE_SMTP_ACCOUNT:-solsolssi@naver.com}"
if pw="$(security find-generic-password -s "$STATPIPE_SMTP_SERVICE" -a "$STATPIPE_SMTP_ACCOUNT" -w 2>/dev/null)"; then
  export STATPIPE_SMTP_PASSWORD="$pw"
  echo "메일 비밀번호: 키체인에서 읽음 ($STATPIPE_SMTP_ACCOUNT)"
else
  echo "경고: 키체인에 메일 비밀번호가 없습니다. 메일 발송이 로그인 오류로 실패합니다." >&2
  echo "      security add-generic-password -U -s $STATPIPE_SMTP_SERVICE -a $STATPIPE_SMTP_ACCOUNT -w" >&2
fi
unset pw
