#!/usr/bin/env bash
# Tailscale 이름(기기 이름·tailnet 이름)이 바뀐 뒤 Seafile 주소와 Funnel 을 새 이름에 맞춘다.
# 사용: ./set-hostname.sh            (현재 Tailscale 이름을 자동으로 읽음)
#       ./set-hostname.sh 새.호스트.ts.net
set -euo pipefail
cd "$(dirname "$0")"

NEW="${1:-$(tailscale status --self --json | python3 -I -c 'import json,sys;print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')}"
OLD="$(grep -oP '^SEAFILE_SERVER_HOSTNAME=\K.*' .env)"
[ -n "$NEW" ] || { echo "새 호스트 이름을 알 수 없습니다"; exit 1; }
echo "Seafile 주소: $OLD -> $NEW"

sed -i "s#^SEAFILE_SERVER_HOSTNAME=.*#SEAFILE_SERVER_HOSTNAME=$NEW#" .env
sed -i "s#^SEAFILE_SERVER_HOSTNAME=.*#SEAFILE_SERVER_HOSTNAME=$NEW#" .env.example
sed -i "s#https://[A-Za-z0-9.-]*\.ts\.net#https://$NEW#g" compose.yaml ../README.md
# seahub_settings.py 는 컨테이너가 처음 만들 때만 .env 를 반영하므로 직접 고친다
docker exec seafile sed -i -E \
  -e "s#^SERVICE_URL = .*#SERVICE_URL = \"https://$NEW\"#" \
  -e "s#^FILE_SERVER_ROOT = .*#FILE_SERVER_ROOT = 'https://$NEW/seafhttp'#" \
  /shared/seafile/conf/seahub_settings.py
docker compose up -d >/dev/null   # .env 변경 반영 (컨테이너 재생성)
docker compose restart seafile >/dev/null

# Funnel 설정은 이전 이름에 묶여 있으므로 다시 건다
tailscale funnel reset >/dev/null 2>&1 || true
tailscale funnel --bg 8000

for _ in $(seq 1 40); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/accounts/login/)" = 200 ] && break; sleep 3
done
curl -s -o /dev/null -w "https://$NEW -> HTTP %{http_code}\n" --max-time 60 "https://$NEW/accounts/login/"
