#!/bin/bash
# 외부(인터넷)에서 접속할 수 있게 연다 — Tailscale Funnel 사용.
#   Superset 대시보드  https://<이 맥 이름>.<tailnet>.ts.net/
#   자료 제출·현황      https://<이 맥 이름>.<tailnet>.ts.net:8443/submit
# 준비: Tailscale 앱 설치(App Store 판 또는 standalone 판) → 로그인.
# 처음 실행 때 HTTPS·Funnel 사용 동의 화면 주소가 나오면 브라우저로 열어 허용한 뒤 이 스크립트를 다시 실행하세요.
# Airflow(8080)는 공개하지 않습니다(관리자 전용).
set -euo pipefail
TS="$(command -v tailscale || true)"
if [ -z "$TS" ] && [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then
  TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
fi
if [ -z "$TS" ]; then
  echo "Tailscale이 설치되어 있지 않습니다. https://tailscale.com/download 에서 맥용을 설치하고 로그인하세요."; exit 1
fi
"$TS" status >/dev/null 2>&1 || { echo "Tailscale에 로그인되어 있지 않습니다. 메뉴바의 Tailscale 아이콘에서 로그인하세요."; exit 1; }

for port in 8088 8050; do
  if ! curl -fs -o /dev/null "http://127.0.0.1:$port/health"; then
    echo "⚠ 127.0.0.1:$port 가 응답하지 않습니다. 먼저 실행하세요:"
    [ $port = 8088 ] && echo "   bash $(dirname "$0")/../superset/run_superset.sh"
    [ $port = 8050 ] && echo "   bash $(dirname "$0")/run_web.sh"
  fi
done

echo "▶ Superset(8088) → https 443 공개"
"$TS" funnel --bg 8088
echo "▶ 자료 제출(8050) → https 8443 공개"
"$TS" funnel --bg --https=8443 8050
echo ""
"$TS" funnel status
echo ""
echo "✅ 위에 나온 https 주소를 담당자에게 알려 주세요. 닫을 때: bash $(dirname "$0")/close_external.sh"
