"""홈서버 상태 수집기.

1분마다 sample() 을 호출하면
  - RAPL 에너지 카운터(µJ) 증가분 → 그 1분 동안 쓴 CPU 패키지 에너지(J)
  - CPU 사용률(직전 호출 이후 평균), RAM/스왑, CPU 온도, load
를 SQLite 에 1행씩 쌓는다. 리포트는 원하는 구간을 SQL 로 집계한다.
"""
from __future__ import annotations

import glob
import os
import shutil
import sqlite3
import time
from dataclasses import dataclass

import psutil

RETENTION_DAYS = 35


class RaplReader:
    """/sys/devices/virtual/powercap/intel-rapl:N (package 도메인) 누적 카운터 읽기."""

    def __init__(self, root: str):
        self.domains: list[tuple[str, int]] = []  # (energy_uj 경로, max_energy_range_uj)
        for d in sorted(glob.glob(os.path.join(root, "intel-rapl", "intel-rapl:[0-9]"))
                        or glob.glob(os.path.join(root, "intel-rapl:[0-9]"))):
            try:
                with open(os.path.join(d, "name")) as f:
                    if not f.read().strip().startswith("package"):
                        continue
                with open(os.path.join(d, "max_energy_range_uj")) as f:
                    max_range = int(f.read())
                self.domains.append((os.path.join(d, "energy_uj"), max_range))
            except OSError:
                continue
        self._last: list[int] | None = None
        self.error: str | None = None if self.domains else f"RAPL 도메인을 찾지 못함 ({root})"

    def read_delta_j(self) -> float | None:
        """직전 호출 이후 소비 에너지(J). 첫 호출이나 읽기 실패 시 None."""
        if not self.domains:
            return None
        try:
            now = []
            for path, _ in self.domains:
                with open(path) as f:
                    now.append(int(f.read()))
        except OSError as e:  # 권한 문제 등
            self.error = f"RAPL 읽기 실패: {e}"
            return None
        self.error = None
        prev, self._last = self._last, now
        if prev is None:
            return None
        total_uj = 0
        for (cur, (_, max_range), old) in zip(now, self.domains, prev):
            diff = cur - old
            if diff < 0:  # 카운터 한 바퀴 돌았음
                diff += max_range
            total_uj += diff
        return total_uj / 1e6


def _cpu_temp() -> float | None:
    try:
        temps = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return None
    for key in ("coretemp", "k10temp", "zenpower", "acpitz"):
        if temps.get(key):
            return max(t.current for t in temps[key])
    for entries in temps.values():
        if entries:
            return max(t.current for t in entries)
    return None


@dataclass
class Window:
    seconds: int
    samples: int
    energy_wh: float | None
    avg_w: float | None
    cpu_avg: float | None
    cpu_max: float | None
    mem_avg: float | None
    mem_max: float | None
    temp_max: float | None


class SysMon:
    def __init__(self, db_path: str, rapl_root: str, disk_path: str):
        self.db_path = db_path
        self.disk_path = disk_path
        self.rapl = RaplReader(rapl_root)
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS samples (
                ts INTEGER PRIMARY KEY, dt REAL, energy_j REAL,
                cpu REAL, mem REAL, mem_used_mb REAL, swap REAL,
                temp REAL, load1 REAL)"""
        )
        self._db.commit()
        self._last_ts: float | None = None
        psutil.cpu_percent(interval=None)  # 기준점
        self.rapl.read_delta_j()  # 기준점
        self._last_ts = time.time()
        self.latest: dict = {}

    def sample(self) -> dict:
        now = time.time()
        dt = now - (self._last_ts or now)
        self._last_ts = now
        energy = self.rapl.read_delta_j()
        vm = psutil.virtual_memory()
        row = {
            "ts": int(now),
            "dt": dt,
            "energy_j": energy,
            "cpu": psutil.cpu_percent(interval=None),
            "mem": vm.percent,
            "mem_used_mb": (vm.total - vm.available) / 2**20,
            "swap": psutil.swap_memory().percent,
            "temp": _cpu_temp(),
            "load1": os.getloadavg()[0],
        }
        # 재시작 직후처럼 간격이 비정상이면 에너지는 버린다 (평균 W 왜곡 방지)
        if energy is not None and not (20 <= dt <= 180):
            row["energy_j"] = None
        self._db.execute(
            "INSERT OR REPLACE INTO samples VALUES (:ts,:dt,:energy_j,:cpu,:mem,:mem_used_mb,:swap,:temp,:load1)",
            row,
        )
        self._db.execute("DELETE FROM samples WHERE ts < ?", (int(now) - RETENTION_DAYS * 86400,))
        self._db.commit()
        self.latest = row
        return row

    def window(self, seconds: int) -> Window:
        since = int(time.time()) - seconds
        r = self._db.execute(
            """SELECT COUNT(*), SUM(energy_j), SUM(CASE WHEN energy_j IS NOT NULL THEN dt END),
                      AVG(cpu), MAX(cpu), AVG(mem), MAX(mem), MAX(temp)
               FROM samples WHERE ts >= ?""",
            (since,),
        ).fetchone()
        n, ej, edt, cpu_avg, cpu_max, mem_avg, mem_max, temp_max = r
        return Window(
            seconds=seconds,
            samples=n or 0,
            energy_wh=(ej / 3600) if ej is not None else None,
            avg_w=(ej / edt) if ej and edt else None,
            cpu_avg=cpu_avg, cpu_max=cpu_max, mem_avg=mem_avg, mem_max=mem_max, temp_max=temp_max,
        )

    def hourly_series(self, hours: int = 24) -> list[tuple[int, float | None, float | None]]:
        """최근 N시간을 1시간 단위로: (시작 ts, Wh, 평균 CPU%)"""
        since = int(time.time()) - hours * 3600
        rows = self._db.execute(
            """SELECT (ts / 3600) * 3600 AS h, SUM(energy_j) / 3600.0, AVG(cpu)
               FROM samples WHERE ts >= ? GROUP BY h ORDER BY h""",
            (since,),
        ).fetchall()
        return rows

    def disk(self) -> tuple[float, float, float]:
        du = shutil.disk_usage(self.disk_path)
        return du.used / 2**30, du.total / 2**30, du.used / du.total * 100

    @staticmethod
    def uptime_s() -> float:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
