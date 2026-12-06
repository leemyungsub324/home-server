"""기상청 단기예보·초단기실황 + 에어코리아 미세먼지 (공공데이터포털)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

KMA = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0"
AIR = "https://apis.data.go.kr/B552584/ArpltnInforInqireSvc/getMsrstnAcctoRltmMesureDnsty"

SKY = {"1": "맑음", "3": "구름많음", "4": "흐림"}
PTY = {"0": "", "1": "비", "2": "비/눈", "3": "눈", "4": "소나기", "5": "빗방울", "6": "빗방울/눈날림", "7": "눈날림"}
GRADE = {"1": "좋음", "2": "보통", "3": "나쁨", "4": "매우나쁨"}


def latlon_to_grid(lat: float, lon: float) -> tuple[int, int]:
    """기상청 LCC 격자 변환 (공식 문서의 변환식)."""
    RE, GRID, SLAT1, SLAT2, OLON, OLAT, XO, YO = 6371.00877, 5.0, 30.0, 60.0, 126.0, 38.0, 43, 136
    D = math.pi / 180.0
    re = RE / GRID
    slat1, slat2, olon, olat = SLAT1 * D, SLAT2 * D, OLON * D, OLAT * D
    sn = math.log(math.cos(slat1) / math.cos(slat2)) / math.log(
        math.tan(math.pi * 0.25 + slat2 * 0.5) / math.tan(math.pi * 0.25 + slat1 * 0.5))
    sf = math.tan(math.pi * 0.25 + slat1 * 0.5) ** sn * math.cos(slat1) / sn
    ro = re * sf / math.tan(math.pi * 0.25 + olat * 0.5) ** sn
    ra = re * sf / math.tan(math.pi * 0.25 + lat * D * 0.5) ** sn
    theta = lon * D - olon
    theta = (theta + math.pi) % (2 * math.pi) - math.pi
    theta *= sn
    return int(ra * math.sin(theta) + XO + 0.5), int(ro - ra * math.cos(theta) + YO + 0.5)


@dataclass
class DayFcst:
    tmin: float | None = None
    tmax: float | None = None
    pop_max: int = 0
    rain_hours: list[str] = field(default_factory=list)  # "15시 비"
    sky_am: str = ""
    sky_pm: str = ""


@dataclass
class Weather:
    now_temp: float | None = None
    now_desc: str = ""
    humidity: float | None = None
    wind: float | None = None
    today: DayFcst = field(default_factory=DayFcst)
    tomorrow: DayFcst = field(default_factory=DayFcst)
    pm10: str = ""
    pm25: str = ""
    errors: list[str] = field(default_factory=list)


async def _kma(client: httpx.AsyncClient, op: str, key: str, base: datetime, nx: int, ny: int, rows: int) -> list[dict]:
    r = await client.get(f"{KMA}/{op}", params={
        "serviceKey": key, "pageNo": 1, "numOfRows": rows, "dataType": "JSON",
        "base_date": base.strftime("%Y%m%d"), "base_time": base.strftime("%H%M"), "nx": nx, "ny": ny,
    })
    r.raise_for_status()
    body = r.json()["response"]
    if body["header"]["resultCode"] != "00":
        raise RuntimeError(body["header"]["resultMsg"])
    return body["body"]["items"]["item"]


def _sky_label(sky: str | None, pty: str | None) -> str:
    if pty and pty != "0":
        return PTY.get(pty, "강수")
    return SKY.get(sky or "", "")


def _day(items: list[dict], date: str) -> DayFcst:
    d = DayFcst()
    by_time: dict[str, dict[str, str]] = {}
    tmps = []
    for it in items:
        if it["fcstDate"] != date:
            continue
        cat, val, t = it["category"], it["fcstValue"], it["fcstTime"]
        by_time.setdefault(t, {})[cat] = val
        if cat == "TMN":
            d.tmin = float(val)
        elif cat == "TMX":
            d.tmax = float(val)
        elif cat == "TMP":
            tmps.append(float(val))
    if d.tmin is None and tmps:
        d.tmin = min(tmps)
    if d.tmax is None and tmps:
        d.tmax = max(tmps)
    for t, v in sorted(by_time.items()):
        hour = int(t[:2])
        if 6 <= hour <= 22:
            d.pop_max = max(d.pop_max, int(v.get("POP", 0) or 0))
            if v.get("PTY", "0") != "0":
                d.rain_hours.append(f"{hour}시 {PTY.get(v['PTY'], '강수')}")
    am, pm = by_time.get("0900", {}), by_time.get("1500", {})
    d.sky_am, d.sky_pm = _sky_label(am.get("SKY"), am.get("PTY")), _sky_label(pm.get("SKY"), pm.get("PTY"))
    return d


async def fetch(key: str, lat: float, lon: float, station: str, now: datetime) -> Weather:
    w = Weather()
    if not key:
        w.errors.append("DATA_GO_KR_KEY 미설정")
        return w
    nx, ny = latlon_to_grid(lat, lon)
    async with httpx.AsyncClient(timeout=15) as client:
        # 1) 단기예보: 02시 발표분(02:10 이후 제공)이 오늘 최저/최고를 모두 포함
        base = now.replace(hour=2, minute=0, second=0, microsecond=0)
        if now < base + timedelta(minutes=15):
            base = (base - timedelta(days=1)).replace(hour=23)
        try:
            items = await _kma(client, "getVilageFcst", key, base, nx, ny, 1000)
            w.today = _day(items, now.strftime("%Y%m%d"))
            w.tomorrow = _day(items, (now + timedelta(days=1)).strftime("%Y%m%d"))
        except Exception as e:  # noqa: BLE001
            w.errors.append(f"단기예보 실패: {e}")

        # 2) 초단기실황: 매시 정시 발표, 약 40분 후 제공
        nb = now.replace(minute=0, second=0, microsecond=0)
        if now.minute < 45:
            nb -= timedelta(hours=1)
        try:
            items = await _kma(client, "getUltraSrtNcst", key, nb, nx, ny, 20)
            v = {it["category"]: it["obsrValue"] for it in items}
            w.now_temp = float(v["T1H"]) if "T1H" in v else None
            w.humidity = float(v["REH"]) if "REH" in v else None
            w.wind = float(v["WSD"]) if "WSD" in v else None
            w.now_desc = PTY.get(v.get("PTY", "0"), "")
        except Exception as e:  # noqa: BLE001
            w.errors.append(f"실황 실패: {e}")

        # 3) 미세먼지 (AIR_STATION 비우면 생략. 에어코리아 활용신청 별도 필요 — 실패해도 무시)
        if not station:
            return w
        try:
            r = await client.get(AIR, params={
                "serviceKey": key, "returnType": "json", "numOfRows": 1, "pageNo": 1,
                "stationName": station, "dataTerm": "DAILY", "ver": "1.0",
            })
            r.raise_for_status()
            it = r.json()["response"]["body"]["items"][0]
            w.pm10 = f"{it.get('pm10Value', '-')}㎍ {GRADE.get(it.get('pm10Grade') or '', '')}".strip()
            w.pm25 = f"{it.get('pm25Value', '-')}㎍ {GRADE.get(it.get('pm25Grade') or '', '')}".strip()
        except Exception:  # noqa: BLE001
            pass
    return w
