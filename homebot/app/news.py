"""증시 뉴스 RSS 수집. 실패한 피드는 건너뛴다."""
from __future__ import annotations

import asyncio
import calendar
import time
from dataclasses import dataclass
from urllib.parse import quote

import feedparser
import httpx

FEEDS = [
    ("구글뉴스", "https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"),
    ("한국경제", "https://www.hankyung.com/feed/finance"),
    ("매일경제", "https://www.mk.co.kr/rss/50200011/"),
    ("연합뉴스", "https://www.yna.co.kr/rss/economy.xml"),
]
DEFAULT_QUERY = "증시 OR 코스피 OR 뉴욕증시 OR 반도체주 when:1d"


@dataclass
class Item:
    title: str
    link: str
    source: str
    ts: float


async def _feed(client: httpx.AsyncClient, source: str, url: str) -> list[Item]:
    try:
        r = await client.get(url)
        r.raise_for_status()
        parsed = feedparser.parse(r.content)
    except Exception:  # noqa: BLE001
        return []
    items = []
    for e in parsed.entries[:40]:
        t = e.get("published_parsed") or e.get("updated_parsed")
        ts = calendar.timegm(t) if t else time.time()
        title = e.get("title", "").strip()
        src = source
        if source == "구글뉴스" and " - " in title:  # "제목 - 언론사"
            title, src = title.rsplit(" - ", 1)
        items.append(Item(title, e.get("link", ""), src, ts))
    return items


async def fetch(hours: int = 18, extra_queries: list[str] | None = None) -> list[Item]:
    urls = [(s, u.format(q=quote(DEFAULT_QUERY))) for s, u in FEEDS]
    for q in extra_queries or []:
        urls.append(("구글뉴스", FEEDS[0][1].format(q=quote(f"{q} when:1d"))))
    async with httpx.AsyncClient(timeout=10, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 homebot/1.0"}) as client:
        results = await asyncio.gather(*(_feed(client, s, u) for s, u in urls))
    cutoff = time.time() - hours * 3600
    seen, out = set(), []
    for it in sorted((i for r in results for i in r), key=lambda i: -i.ts):
        key = it.title.replace(" ", "")[:30]
        if it.ts < cutoff or key in seen or not it.title:
            continue
        seen.add(key)
        out.append(it)
    return out[:60]
