#!/usr/bin/env bash
# sudo bash install.sh — smartmontools 설치, systemd 타이머 등록, 두 작업 1회 실행
set -euo pipefail
cd "$(dirname "$0")"
apt-get install -y smartmontools >/dev/null
systemctl disable --now smartd 2>/dev/null || true   # 자체 점검 데몬 대신 타이머 사용(메일 설정 불필요)
install -m 644 systemd/*.service systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now hostjobs-smart.timer hostjobs-seafile-gc.timer
echo "== SMART 점검"; systemctl start hostjobs-smart.service; cat status/smart.json; echo
echo "== Seafile GC"; systemctl start hostjobs-seafile-gc.service; cat status/seafile-gc.json; echo
systemctl list-timers 'hostjobs-*' --no-pager
