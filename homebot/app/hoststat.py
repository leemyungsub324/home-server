"""호스트 작업(hostjobs) 결과 읽기: HDD SMART 점검·Seafile 정리.

호스트의 systemd 타이머가 root 로 작업을 돌리고 JSON 을 남기면, 봇은 읽기 전용으로 읽기만 한다.
(봇 컨테이너에 디스크·Docker 쓰기 권한을 주지 않기 위함)
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass
from html import escape as e


@dataclass
class Smart:
    checked_at: int | None = None
    model: str | None = None
    passed: bool | None = None
    temp_c: int | None = None
    power_on_hours: int | None = None
    reallocated: int | None = None
    pending: int | None = None
    uncorrectable: int | None = None
    crc_errors: int | None = None
    last_selftest: str | None = None
    error: str | None = None

    @property
    def age_h(self) -> float | None:
        return None if self.checked_at is None else (time.time() - self.checked_at) / 3600


@dataclass
class GC:
    finished_at: int | None = None
    ok: bool | None = None
    bytes_before: int | None = None
    bytes_after: int | None = None
    error: str | None = None

    @property
    def freed(self) -> int | None:
        if self.bytes_before is None or self.bytes_after is None:
            return None
        return max(0, self.bytes_before - self.bytes_after)


def _load(path: str) -> tuple[dict | None, str | None]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f), None
    except FileNotFoundError:
        return None, "아직 점검 기록 없음"
    except Exception as ex:  # noqa: BLE001
        return None, f"읽기 실패: {type(ex).__name__}"


def smart(status_dir: str) -> Smart:
    d, err = _load(os.path.join(status_dir, "smart.json"))
    if d is None:
        return Smart(error=err)
    fields = Smart.__dataclass_fields__
    s = Smart(**{k: v for k, v in d.items() if k in fields})
    if s.passed is None:
        s.error = "; ".join(m for m in d.get("messages") or [] if m) or "SMART 정보를 읽지 못함"
    return s


def gc(status_dir: str) -> GC:
    d, err = _load(os.path.join(status_dir, "seafile-gc.json"))
    if d is None:
        return GC(error=err)
    return GC(**{k: v for k, v in d.items() if k in GC.__dataclass_fields__})


def disk(path: str) -> tuple[float, float, float] | None:
    """(used GB, total GB, %) — 경로가 없으면 None."""
    try:
        du = shutil.disk_usage(path)
    except OSError:
        return None
    return du.used / 2**30, du.total / 2**30, du.used / du.total * 100  # sysmon.disk 와 같은 GiB 단위


def problems(s: Smart) -> list[tuple[str, str]]:
    """(중복방지 키, 메시지). 키에 값이 들어가 있어 값이 바뀔 때만 다시 알린다."""
    out: list[tuple[str, str]] = []
    if s.error and s.checked_at is not None:
        out.append((f"smart:err:{s.error}", f"💽 HDD SMART 읽기 실패: {e(s.error)}"))
    if s.passed is False:
        out.append(("smart:failed", "💽 <b>HDD SMART 검사 실패</b> — 곧 고장날 수 있어요. 바로 백업하세요"))
    for key, label in (("reallocated", "재할당 섹터"), ("pending", "불안정(대기) 섹터"),
                       ("uncorrectable", "복구 불가 섹터")):
        v = getattr(s, key)
        if v:
            out.append((f"smart:{key}:{v}", f"💽 HDD {label} {v}개 — 늘어나면 교체를 준비하세요"))
    if s.age_h is not None and s.age_h > 48:
        out.append((f"smart:stale:{s.checked_at}", f"💽 HDD 점검이 {s.age_h:.0f}시간째 안 돌았어요 (hostjobs 타이머 확인)"))
    return out


def temp_problem(s: Smart, temp_limit: float) -> str | None:
    if s.temp_c is not None and s.temp_c >= temp_limit:
        return f"🌡 HDD 온도 {s.temp_c}°C"
    return None


def _gb(b: int | None) -> str:
    if b is None:
        return "-"
    return f"{b / 1e9:.1f} GB" if b >= 1e8 else f"{b / 1e6:.0f} MB"


def _when(ts: int | None) -> str:
    if ts is None:
        return "-"
    h = (time.time() - ts) / 3600
    return f"{h:.0f}시간 전" if h < 48 else f"{h / 24:.0f}일 전"


def smart_line(s: Smart) -> str:
    if s.passed is None:
        return f"SMART {e(s.error or '-')}"
    parts = ["SMART " + ("✅ 정상" if s.passed else "❌ 실패")]
    if s.temp_c is not None:
        parts.append(f"{s.temp_c}°C")
    if s.power_on_hours is not None:
        parts.append(f"가동 {s.power_on_hours:,}h")
    bad = sum(v or 0 for v in (s.reallocated, s.pending, s.uncorrectable))
    parts.append(f"불량 섹터 {bad}")
    return " · ".join(parts)


def gc_line(g: GC) -> str:
    if g.finished_at is None:
        return f"Seafile 정리 {e(g.error or '-')}"
    state = "✅" if g.ok else "❌ 실패"
    return f"Seafile 정리 {state} {_when(g.finished_at)} · {_gb(g.freed)} 반환 · 저장소 {_gb(g.bytes_after)}"


def block(status_dir: str, data_path: str, bar) -> str:
    """/disk 명령용 상세 블록."""
    s, g, d = smart(status_dir), gc(status_dir), disk(data_path)
    lines = ["💽 <b>데이터 HDD</b>"]
    if d:
        used, total, pct = d
        lines.append(f"<code>HDD {bar(pct)} {used:.0f}/{total:.0f} GB ({pct:.0f}%)</code>")
    else:
        lines.append(f"   ⚠️ {e(data_path)} 를 찾을 수 없음 (마운트 확인)")
    lines.append("   " + smart_line(s))
    if s.passed is not None:
        lines.append(f"   재할당 {s.reallocated or 0} · 대기 {s.pending or 0} · 복구불가 {s.uncorrectable or 0}"
                     f" · USB CRC {s.crc_errors or 0}")
        if s.last_selftest:
            lines.append(f"   마지막 자가진단: {e(s.last_selftest)}")
        lines.append(f"   점검 {_when(s.checked_at)} · {e(s.model or '')}")
    lines.append("   " + gc_line(g))
    return "\n".join(lines)
