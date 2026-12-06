"""시장 지표 (Yahoo Finance chart API 직접 호출 — pandas 없이 가볍게)."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

import httpx

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) homebot/1.0"}

# (심볼, 표시명, 소수점)
US = [("^GSPC", "S&P500", 0), ("^IXIC", "나스닥", 0), ("^DJI", "다우", 0), ("^SOX", "반도체(SOX)", 0)]
KR = [("^KS11", "코스피", 2), ("^KQ11", "코스닥", 2)]
MACRO = [("^VIX", "VIX", 1), ("KRW=X", "원/달러", 1), ("^TNX", "미10년", 2),
         ("CL=F", "WTI", 1), ("GC=F", "금", 0), ("BTC-USD", "BTC", 0)]


@dataclass
class Quote:
    sym: str
    name: str
    price: float
    chg_pct: float
    digits: int


async def _one(client: httpx.AsyncClient, sym: str, name: str, digits: int) -> Quote | None:
    try:
        r = await client.get(URL.format(sym=sym), params={"range": "5d", "interval": "1d"})
        r.raise_for_status()
        res = r.json()["chart"]["result"][0]
        meta = res["meta"]
        bars = [(t, c) for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]) if c is not None]
        price = meta.get("regularMarketPrice") or bars[-1][1]
        # 마지막 일봉이 현재가와 같은 세션이면 그 전 봉이 전일 종가
        off = meta.get("gmtoffset", 0)
        same_day = (bars[-1][0] + off) // 86400 == (meta.get("regularMarketTime", bars[-1][0]) + off) // 86400
        prev = bars[-2][1] if same_day and len(bars) >= 2 else bars[-1][1]
        return Quote(sym, name or meta.get("shortName", sym), price, (price / prev - 1) * 100, digits)
    except Exception:  # noqa: BLE001
        return None


async def fetch(groups: list[list[tuple[str, str, int]]]) -> list[list[Quote]]:
    async with httpx.AsyncClient(timeout=10, headers=UA) as client:
        out = []
        for g in groups:
            qs = await asyncio.gather(*(_one(client, s, n, d) for s, n, d in g))
            out.append([q for q in qs if q])
        return out


def fmt(q: Quote) -> str:
    arrow = "▲" if q.chg_pct > 0 else ("▼" if q.chg_pct < 0 else "–")
    return f"{q.name} {q.price:,.{q.digits}f} {arrow}{abs(q.chg_pct):.2f}%"
