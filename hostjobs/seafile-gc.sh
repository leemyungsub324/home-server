#!/usr/bin/env bash
# Seafile 가비지 컬렉션(삭제된 파일·라이브러리가 차지하던 공간 반환) → status/seafile-gc.json
# 실행: root (systemd hostjobs-seafile-gc.timer, 매주 일요일 04:00). Seafile 은 켜둔 채(online GC) 진행
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
DATA="${SEAFILE_DATA:-/srv/data/seafile/seafile/seafile-data}"
OUT="$DIR/status/seafile-gc.json"
LOG="$DIR/status/seafile-gc.log"

size() { du -sb "$DATA" 2>/dev/null | cut -f1; }
start=$(date +%s); before=$(size)
{
  echo "== $(date -Is) 삭제된 라이브러리 정리 (-r)"
  docker exec seafile /scripts/gc.sh -r; rc1=$?
  echo "== $(date -Is) 일반 GC"
  docker exec seafile /scripts/gc.sh; rc2=$?
  echo "== 종료 코드: -r=$rc1 일반=$rc2"
} > "$LOG" 2>&1
after=$(size)
rc=$(( rc1 | rc2 ))
cat > "$OUT.new" <<JSON
{"finished_at": $(date +%s), "started_at": $start, "ok": $([ $rc -eq 0 ] && echo true || echo false),
 "exit_code": $rc, "bytes_before": ${before:-null}, "bytes_after": ${after:-null}}
JSON
chmod 644 "$OUT.new" "$LOG" && mv "$OUT.new" "$OUT"
cat "$OUT"; exit $rc
