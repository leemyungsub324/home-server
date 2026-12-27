"""FlashForge AD5M 상태 조회 (LAN HTTP API, 8898). 조회만 하고 프린터를 조작하지 않는다."""
from __future__ import annotations

import json
import os
import time
from html import escape as e

import httpx

from .config import CFG

ACTIVE = {"printing", "heating", "pause", "paused", "pausing", "busy"}
LABEL = {"ready": "대기", "printing": "출력 중", "heating": "가열 중", "pause": "일시정지", "paused": "일시정지",
         "pausing": "일시정지 중", "busy": "작업 중", "completed": "출력 완료", "cancel": "취소됨",
         "canceled": "취소됨", "error": "오류"}


def enabled() -> bool:
    return bool(CFG.ad5m_host and CFG.ad5m_serial and CFG.ad5m_check_code)


def parse(detail: dict) -> dict:
    """응답에서 화면에 보여줄 값만 고른다 (시리얼·주소·코드는 담지 않는다)."""
    return {
        "online": True,
        "status": str(detail.get("status") or "unknown"),
        "file": str(detail.get("printFileName") or ""),
        "progress": detail.get("printProgress"),          # 0.0 ~ 1.0
        "layer": detail.get("printLayer"),
        "layers": detail.get("targetPrintLayer"),
        "remaining_s": detail.get("estimatedTime"),
        "bed": detail.get("platTemp"),
        "bed_target": detail.get("platTargetTemp"),
        "nozzle": detail.get("rightTemp"),
        "nozzle_target": detail.get("rightTargetTemp"),
        "error": str(detail.get("errorCode") or ""),
    }


async def fetch() -> dict:
    """연결 실패·거절이면 {"online": False}."""
    try:
        async with httpx.AsyncClient(timeout=8, trust_env=False) as c:
            r = await c.post(f"http://{CFG.ad5m_host}:8898/detail",
                             json={"serialNumber": CFG.ad5m_serial, "checkCode": CFG.ad5m_check_code})
            body = r.json()
        if body.get("code") != 0 or not isinstance(body.get("detail"), dict):
            return {"online": False, "reason": str(body.get("message") or "")[:80]}
        return parse(body["detail"])
    except (httpx.HTTPError, ValueError, AttributeError):
        return {"online": False}


def events(prev: dict | None, cur: dict) -> list[str]:
    """직전에 본 상태와 비교해 알릴 일을 돌려준다. prev 는 마지막으로 '연결됐던' 상태."""
    if prev is None or not cur.get("online"):
        return []
    was, now = prev["status"], cur["status"]
    name = e(cur["file"] or prev["file"] or "이름 없음")
    out = []
    if was in ACTIVE and now == "completed":
        out.append(f"✅ <b>3D 출력 완료</b>\n{name}")
    elif was in ACTIVE and now in ("cancel", "canceled"):
        out.append(f"⏹ <b>3D 출력 취소됨</b>\n{name}")
    elif was in ACTIVE and now in ("pause", "paused") and was not in ("pause", "paused", "pausing"):
        out.append(f"⏸ <b>3D 출력 일시정지</b>\n{name}\n필라멘트 등 프린터를 확인해 주세요")
    if (cur["error"] and cur["error"] != prev["error"]) or (now == "error" and was != "error"):
        out.append(f"🚨 <b>3D 프린터 오류</b> {e(cur['error'])}\n{name}")
    return out


def _n(v) -> str:
    return "-" if v is None else f"{v:.0f}"


def _temp(cur, target) -> str:
    return f"{_n(cur)}°C" + (f" → {_n(target)}°C" if target else "")


def block(p: dict) -> str:
    if not p.get("online"):
        return "🖨 <b>3D 프린터</b>\n연결 안 됨 (전원·Wi-Fi 확인)"
    lines = [f"🖨 <b>3D 프린터</b>  {e(LABEL.get(p['status'], p['status']))}"]
    if p["status"] in ACTIVE:
        lines.append(e(p["file"]))
        pct = (p["progress"] or 0) * 100
        lines.append(f"진행 {pct:.0f}%  ({_n(p['layer'])} / {_n(p['layers'])}층)")
        if p["remaining_s"]:
            m = int(p["remaining_s"] // 60)
            lines.append(f"남은 시간 약 {m // 60}시간 {m % 60}분" if m >= 60 else f"남은 시간 약 {m}분")
    lines.append(f"노즐 {_temp(p['nozzle'], p['nozzle_target'])}  ·  베드 {_temp(p['bed'], p['bed_target'])}")
    if p["error"]:
        lines.append(f"⚠️ 오류 코드 {e(p['error'])}")
    return "\n".join(lines)


def export(data_dir: str, p: dict) -> None:
    """대시보드가 읽는 data/public/printer.json."""
    out = os.path.join(data_dir, "public")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "printer.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"updated_at": time.time(), **{k: v for k, v in p.items() if k != "reason"}}, f, ensure_ascii=False)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)
