#!/usr/bin/env bash
# HDD SMART 상태를 읽어 status/smart.json 에 저장 (homebot 이 읽어서 알림)
# 실행: root (systemd hostjobs-smart.timer, 매일)
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
DISK="${SMART_DISK:-/dev/disk/by-id/wwn-0x5000cca8dec5667c}"
OUT="$DIR/status/smart.json"
TMP="$(mktemp "$DIR/status/.smart.XXXXXX")"

# USB 케이스는 SAT 패스스루가 필요한 경우가 많아 자동 → sat 순으로 시도
for dev_type in auto sat; do
  smartctl -j -a -d "$dev_type" "$DISK" > "$TMP"; rc=$?
  # bit0(명령줄 오류)·bit1(장치 열기 실패)이 아니면 읽기 성공
  (( (rc & 3) == 0 )) && break
done
python3 -I - "$TMP" "$rc" "$DISK" <<'PY' > "$OUT.new"
import json, sys, time
path, rc, disk = sys.argv[1], int(sys.argv[2]), sys.argv[3]
try:
    raw = json.load(open(path))
except Exception as ex:
    raw = {"error": str(ex)}
attrs = {a["id"]: a.get("raw", {}).get("value") for a in raw.get("ata_smart_attributes", {}).get("table", [])}
st = raw.get("ata_smart_self_test_log", {}).get("standard", {}).get("table", [])
print(json.dumps({
    "checked_at": int(time.time()),
    "disk": disk,
    "exit_code": rc,
    "model": raw.get("model_name") or raw.get("model_family"),
    "serial": raw.get("serial_number"),
    "passed": raw.get("smart_status", {}).get("passed"),
    "temp_c": raw.get("temperature", {}).get("current"),
    "power_on_hours": raw.get("power_on_time", {}).get("hours"),
    "reallocated": attrs.get(5),
    "pending": attrs.get(197),
    "uncorrectable": attrs.get(198),
    "crc_errors": attrs.get(199),
    "last_selftest": (st[0].get("status", {}).get("string") if st else None),
    "messages": [m.get("string") for m in raw.get("smartctl", {}).get("messages", [])][:3],
}, ensure_ascii=False))
PY
rm -f "$TMP"
chmod 644 "$OUT.new" && mv "$OUT.new" "$OUT"
cat "$OUT"
