"""텔레그램 HTML 메시지 조립."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from html import escape as e

from . import dockerstat, hoststat, market, news, weather
from .config import CFG
from .google_svc import Google, conflicts
from .llm import LLM
from .sysmon import SysMon, Window

log = logging.getLogger(__name__)
WD = "월화수목금토일"


# ───────────────────────── 날씨 ─────────────────────────
def _t(v):
    return "-" if v is None else f"{v:.0f}°"


def weather_block(w: weather.Weather) -> str:
    if w.errors and w.now_temp is None and w.today.tmax is None:
        return f"🌡 <b>날씨</b> 조회 실패: {e('; '.join(w.errors))}"
    d, tm = w.today, w.tomorrow
    lines = [f"🌡 <b>{e(CFG.location_name)}</b>  지금 {_t(w.now_temp)} {e(w.now_desc)}".rstrip()]
    sky = " → ".join(x for x in (d.sky_am, d.sky_pm) if x)
    lines.append(f"   오늘 {_t(d.tmin)} / {_t(d.tmax)}  {e(sky)}  강수확률 {d.pop_max}%")
    if d.rain_hours:
        lines.append(f"   ☂️ 우산 챙기세요: {e(', '.join(d.rain_hours[:4]))}")
    elif d.pop_max >= 60:
        lines.append("   ☂️ 강수확률이 높아요, 우산 챙기세요")
    if d.tmin is not None and d.tmin <= 0:
        lines.append("   🧣 영하권이에요, 따뜻하게 입으세요")
    if w.pm10 or w.pm25:
        lines.append(f"   미세 {e(w.pm10)} · 초미세 {e(w.pm25)}")
    lines.append(f"   내일 {_t(tm.tmin)} / {_t(tm.tmax)}  강수확률 {tm.pop_max}%")
    return "\n".join(lines)


# ───────────────────────── 시장·뉴스 ─────────────────────────
async def market_and_news(llm: LLM) -> str:
    wl = [(s, "", 0 if s.endswith((".KS", ".KQ")) else 2) for s in CFG.watchlist]
    (us, kr, macro, watch), items = await asyncio.gather(
        market.fetch([market.US, market.KR, market.MACRO, wl]),
        news.fetch(),
    )
    lines = ["📈 <b>시장</b>"]
    if us:
        lines.append("   🇺🇸 " + " · ".join(e(market.fmt(q)) for q in us))
    if kr:
        lines.append("   🇰🇷 " + " · ".join(e(market.fmt(q)) for q in kr))
    if macro:
        lines.append("   " + " · ".join(e(market.fmt(q)) for q in macro))
    if watch:
        lines.append("   ⭐ " + " · ".join(e(market.fmt(q)) for q in watch))

    lines.append("\n📰 <b>주식 뉴스</b>")
    if not items:
        lines.append("   뉴스를 가져오지 못했어요")
        return "\n".join(lines)
    summary = None
    if llm.enabled:
        heads = [{"idx": i, "title": it.title, "source": it.source} for i, it in enumerate(items[:40])]
        mk = {q.name: {"price": round(q.price, 2), "chg_pct": round(q.chg_pct, 2)} for q in us + kr + macro + watch}
        summary = await llm.news(heads, mk, CFG.watchlist)
    if summary:
        lines.insert(1, f"   💬 {e(summary['market_comment'])}")
        for p in summary["picks"][:5]:
            if 0 <= p["idx"] < len(items):
                it = items[p["idx"]]
                lines.append(f"• <a href=\"{e(it.link)}\">{e(it.title)}</a> <i>({e(it.source)})</i>\n   └ {e(p['summary'])}")
    else:
        for it in items[:7]:
            lines.append(f"• <a href=\"{e(it.link)}\">{e(it.title)}</a> <i>({e(it.source)})</i>")
    return "\n".join(lines)


# ───────────────────────── 메일·일정 ─────────────────────────
async def mail_block(g: Google, llm: LLM, now: datetime) -> str:
    if not g.available:
        return "📧 <b>메일</b> Google 연동 전 (secrets/token.json 없음)"
    since = (now - timedelta(days=1)).replace(hour=CFG.mail_since_hour, minute=0, second=0, microsecond=0)
    try:
        mails = await g.mails_since(since)
    except Exception as ex:  # noqa: BLE001
        log.exception("gmail")
        return f"📧 <b>메일</b> 조회 실패: {e(str(ex)[:120])}"
    head = f"📧 <b>간밤 메일</b> (어제 {CFG.mail_since_hour}시 이후 {len(mails)}통)"
    if not mails:
        return head + "\n   새 메일 없음"
    tri = await llm.mails([{"idx": i, "from": m.sender, "subject": m.subject, "snippet": m.snippet}
                           for i, m in enumerate(mails)]) if llm.enabled else None
    lines = [head]
    if tri:
        order = {"high": 0, "normal": 1, "low": 2}
        rows = sorted(tri["items"], key=lambda x: order[x["priority"]])
        low = sum(1 for r in rows if r["priority"] == "low")
        for r in rows:
            if r["priority"] == "low" or not (0 <= r["idx"] < len(mails)):
                continue
            m = mails[r["idx"]]
            icon = "🔴" if r["needs_reply"] else ("🟠" if r["priority"] == "high" else "⚪")
            lines.append(f"{icon} <a href=\"{e(m.link)}\">{e(m.sender)}</a> — {e(r['summary'])}")
        if low:
            lines.append(f"   (뉴스레터·자동발송 {low}통 생략)")
    else:
        for m in sorted(mails, key=lambda m: not m.important)[:10]:
            star = "⭐ " if m.important else ""
            lines.append(f"• {star}<a href=\"{e(m.link)}\">{e(m.sender)}</a>: {e(m.subject)}")
    return "\n".join(lines)


def _ev_line(ev, with_day: bool) -> str:
    day = f"{ev.start.month}/{ev.start.day}({WD[ev.start.weekday()]}) " if with_day else ""
    tm = "종일" if ev.all_day else ev.start.strftime("%H:%M")
    loc = f" @{e(ev.location[:20])}" if ev.location else ""
    return f"   {day}{tm} {e(ev.title)}{loc}"


async def calendar_block(g: Google, now: datetime, days: int = 7) -> str:
    if not g.available:
        return "📅 <b>일정</b> Google 연동 전"
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        evs = await g.events(start, days + 1)
    except Exception as ex:  # noqa: BLE001
        log.exception("calendar")
        return f"📅 <b>일정</b> 조회 실패: {e(str(ex)[:120])}"
    tomorrow = start + timedelta(days=1)
    today = [x for x in evs if x.start < tomorrow and x.end > start]
    later = [x for x in evs if x.start >= tomorrow]
    lines = ["📅 <b>오늘 일정</b>"]
    lines += [_ev_line(x, False) for x in today] or ["   없음"]
    lines.append(f"\n🗓 <b>앞으로 {days}일</b>")
    lines += [_ev_line(x, True) for x in later[:15]] or ["   없음"]
    if len(later) > 15:
        lines.append(f"   … 외 {len(later) - 15}건")
    for a, b in conflicts(evs)[:3]:
        lines.append(f"   ⚠️ 겹침: {a.start:%m/%d %H:%M} {e(a.title)} ↔ {e(b.title)}")
    return "\n".join(lines)


# ───────────────────────── 아침 브리핑 ─────────────────────────
async def morning_brief(g: Google, llm: LLM, mon: SysMon, now: datetime, offday: bool) -> list[str]:
    tag = " · 휴일" if offday else ""
    title = f"☀️ <b>{now.month}/{now.day}({WD[now.weekday()]}) 아침 브리핑</b>{tag}"
    w, mk, ml, cal = await asyncio.gather(
        weather.fetch(CFG.data_go_kr_key, CFG.lat, CFG.lon, CFG.air_station, now),
        market_and_news(llm),
        mail_block(g, llm, now) if CFG.google_enabled else asyncio.sleep(0, ""),
        calendar_block(g, now) if CFG.google_enabled else asyncio.sleep(0, ""),
        return_exceptions=True,
    )
    def ok(x):
        return f"⚠️ {e(type(x).__name__)}: {e(str(x)[:120])}" if isinstance(x, BaseException) else x
    d = mon.window(86400)
    srv = power_block(mon) + f"\n   지난 24시간 평균 CPU {_pct(d.cpu_avg)} · RAM {_pct(d.mem_avg)}"
    s = hoststat.smart(CFG.hostjobs_dir)
    hd = hoststat.disk(CFG.data_disk_path)
    hdd = f"💽 HDD {hd[2]:.0f}% 사용 · " if hd else "💽 "
    srv += f"\n{hdd}{hoststat.smart_line(s)}\n   {hoststat.gc_line(hoststat.gc(CFG.hostjobs_dir))}"
    wtxt = ok(w) if isinstance(w, BaseException) else weather_block(w)
    part1 = "\n\n".join(x for x in (title, wtxt, ok(cal)) if x)
    part2 = "\n\n".join(x for x in (ok(mk), ok(ml), srv) if x)
    return [part1, part2]  # 텔레그램 4096자 제한 때문에 두 메시지로


# ───────────────────────── 서버 리포트 ─────────────────────────
def _wh(v):
    if v is None:
        return "-"
    return f"{v / 1000:.2f} kWh" if v >= 1000 else f"{v:.1f} Wh"


def _pct(v):
    return "-" if v is None else f"{v:.0f}%"


def _w(win: Window) -> str:
    return "-" if win.avg_w is None else f"{win.avg_w:.1f} W"


def _bar(v: float | None, width: int = 10) -> str:
    if v is None:
        return "·" * width
    n = round(max(0, min(100, v)) / 100 * width)
    return "█" * n + "░" * (width - n)


def power_block(mon: SysMon) -> str:
    """전력 사용 요약 (아침 브리핑·/status 용)."""
    h, d, wk = mon.window(3600), mon.window(86400), mon.window(7 * 86400)
    lines = [
        "⚡ <b>CPU 패키지 전력 (RAPL)</b>",
        f"<code>1시간  {_wh(h.energy_wh):>10}  평균 {_w(h)}</code>",
        f"<code>1일    {_wh(d.energy_wh):>10}  평균 {_w(d)}</code>",
        f"<code>1주일  {_wh(wk.energy_wh):>10}  평균 {_w(wk)}</code>",
    ]
    if wk.avg_w is not None:
        month_kwh = wk.avg_w * 24 * 30 / 1000
        lines.append(f"   ↳ 이 추세면 한 달 약 {month_kwh:.1f} kWh ≈ {month_kwh * CFG.kwh_price:,.0f}원 (CPU만, 추정)")
    if mon.rapl.error:
        lines.append(f"   ⚠️ {e(mon.rapl.error)}")
    return "\n".join(lines)


async def server_report(mon: SysMon, title: str = "🖥 <b>홈서버 리포트</b>", power: bool = False) -> str:
    """매시 리포트는 power=False (전력은 아침 브리핑에서 하루 한 번), /status 는 power=True."""
    h = mon.window(3600)
    cur = mon.latest or {}
    up = mon.uptime_s()
    used, total, pct = mon.disk()
    lines = [f"{title}  <i>{datetime.now(CFG.tz):%H:%M}</i>"]
    if power:
        lines += ["", power_block(mon)]
    lines += [
        "",
        "📊 <b>최근 1시간</b>",
        f"<code>CPU {_bar(h.cpu_avg)} 평균 {_pct(h.cpu_avg)} / 최대 {_pct(h.cpu_max)}</code>",
        f"<code>RAM {_bar(h.mem_avg)} 평균 {_pct(h.mem_avg)} / 최대 {_pct(h.mem_max)}</code>",
        f"<code>DSK {_bar(pct)} {used:.0f}/{total:.0f} GB ({pct:.0f}%)</code>",
    ]
    if (hd := hoststat.disk(CFG.data_disk_path)):
        lines.append(f"<code>HDD {_bar(hd[2])} {hd[0]:.0f}/{hd[1]:.0f} GB ({hd[2]:.0f}%)</code>")
    extra = []
    if h.temp_max is not None:
        extra.append(f"CPU 최고 {h.temp_max:.0f}°C")
    if cur.get("swap") is not None:
        extra.append(f"스왑 {cur['swap']:.0f}%")
    if cur.get("load1") is not None:
        extra.append(f"load {cur['load1']:.2f}")
    extra.append(f"가동 {int(up // 86400)}일 {int(up % 86400 // 3600)}시간")
    lines.append("   " + " · ".join(extra))
    lines.append(f"   (1시간 샘플 {min(h.samples, 60)}/60)")

    try:
        cs = await dockerstat.list_containers(CFG.docker_socket)
    except Exception as ex:  # noqa: BLE001
        cs, lines = None, lines + [f"\n🐳 Docker 조회 실패: {e(str(ex)[:80])}"]
    if cs is not None:
        lines.append("\n🐳 <b>컨테이너</b>")
        for c in cs:
            ok = c.state == "running" and c.health != "unhealthy"
            star = "⭐" if c.name in CFG.watch_containers else ""
            lines.append(f"   {'🟢' if ok else '🔴'} {star}{e(c.name)} — {e(c.status)}")
    return "\n".join(lines)


def power_chart(mon: SysMon) -> str:
    rows = mon.hourly_series(24)
    if not rows:
        return "아직 데이터가 없어요"
    peak = max((r[1] or 0) for r in rows) or 1
    lines = ["⚡ <b>최근 24시간 시간대별 CPU 전력</b>", "<code>"]
    for ts, wh, cpu in rows:
        t = datetime.fromtimestamp(ts, CFG.tz)
        bar = "█" * round((wh or 0) / peak * 12)
        lines.append(f"{t:%H}시 {bar:<12} {wh or 0:5.1f}Wh CPU{cpu or 0:3.0f}%")
    lines.append("</code>")
    return "\n".join(lines)
