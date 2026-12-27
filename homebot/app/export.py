"""대시보드용 서버 상태를 data/public/server.json 으로 내보낸다 (대시보드는 이 폴더만 읽는다)."""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict
from datetime import datetime

from . import hoststat


def write(data_dir: str, status_dir: str, data_path: str, mon, row: dict, containers) -> None:
    disk = hoststat.disk(data_path)
    sys_used, sys_total, sys_pct = mon.disk()
    day = mon.window(86400)
    data = {
        "updated_at": time.time(),
        "cpu": row.get("cpu"), "mem": row.get("mem"), "temp": row.get("temp"), "load1": row.get("load1"),
        "uptime_s": mon.uptime_s(),
        "avg_w_24h": day.avg_w, "energy_wh_24h": day.energy_wh,
        "system_disk": {"used_gb": sys_used, "total_gb": sys_total, "pct": sys_pct},
        "data_disk": None if disk is None else {"used_gb": disk[0], "total_gb": disk[1], "pct": disk[2]},
        "smart": {k: v for k, v in asdict(hoststat.smart(status_dir)).items() if k != "model"},
        "containers": [{"name": c.name, "state": c.state, "health": c.health} for c in containers],
    }
    out = os.path.join(data_dir, "public")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "server.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)


def login_locked_at(path: str) -> float | None:
    """대시보드가 로그인 잠금을 건 시각. 최근 1시간 것만 돌려준다."""
    try:
        with open(path, encoding="utf-8") as f:
            ts = float(json.load(f)["locked_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return ts if time.time() - ts < 3600 else None


def when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")
