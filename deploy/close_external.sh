#!/bin/bash
# 외부 공개를 모두 닫는다 (Tailscale Serve/Funnel 설정 초기화). 프로그램 자체는 계속 돈다.
set -euo pipefail
TS="$(command -v tailscale || echo /Applications/Tailscale.app/Contents/MacOS/Tailscale)"
"$TS" serve reset
echo "외부 공개를 닫았습니다."
"$TS" funnel status || true
