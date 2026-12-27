"""홈봇: 아침 브리핑 + 홈서버 모니터링 텔레그램 봇 (단일 프로세스)."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, time as dtime, timedelta

import holidays
from telegram import BotCommand, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes, filters

from . import export, hoststat, mfp, printbot, printer, report, weather
from .config import CFG
from .google_svc import Google
from .llm import LLM
from .sysmon import SysMon

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("apscheduler").setLevel(logging.WARNING)
log = logging.getLogger("homebot")

KR_HOLIDAYS = holidays.country_holidays("KR")
MON = SysMon(os.path.join(CFG.data_dir, "sysmon.sqlite3"), CFG.rapl_root, CFG.data_dir)
GOOGLE = Google(CFG.secrets_dir, CFG.tz)
LLM_ = LLM(CFG.anthropic_api_key, CFG.llm_model)
STATE = {"hourly": CFG.hourly_report, "alerts": {}, "seen": set(), "printer": None}  # alerts: key -> 마지막 알림 시각, seen: 한 번만 알릴 키
ALLOWED = filters.Chat(chat_id=[CFG.chat_id, *CFG.family_chat_ids])
ONLY_ME = filters.Chat(chat_id=CFG.chat_id)
OWNER_COMMANDS = {"mail", "today", "week", "hourly"}  # 가족에게는 열지 않는 명령


def is_offday(d) -> bool:
    return d.weekday() >= 5 or d in KR_HOLIDAYS


async def send(ctx: ContextTypes.DEFAULT_TYPE, text: str, silent: bool = False,
               chat_id: int | None = None) -> None:  # chat_id 가 없으면 주인에게
    await ctx.bot.send_message(chat_id or CFG.chat_id, text, parse_mode=ParseMode.HTML,
                               disable_web_page_preview=True, disable_notification=silent)


# ───────────────────────── 스케줄 작업 ─────────────────────────
async def job_sample(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    row = await asyncio.to_thread(MON.sample)
    # 즉시 경보 (같은 종류는 1시간에 한 번만)
    checks = []
    if row["temp"] is not None and row["temp"] >= CFG.alert_cpu_temp:
        checks.append(("temp", f"🔥 CPU 온도 {row['temp']:.0f}°C"))
    mem5 = MON.window(300).mem_avg
    if mem5 is not None and mem5 >= CFG.alert_mem_pct:
        checks.append(("mem", f"🧠 RAM 5분 평균 {mem5:.0f}%"))
    used, total, pct = MON.disk()
    if pct >= CFG.alert_disk_pct:
        checks.append(("disk", f"💾 디스크 {pct:.0f}% 사용"))
    cs = []
    try:
        from .dockerstat import list_containers
        cs = await list_containers(CFG.docker_socket) or []
        names = {c.name: c for c in cs}
        for want in CFG.watch_containers:
            c = names.get(want)
            if c is None or c.state != "running" or c.health == "unhealthy":
                checks.append((f"ctr:{want}", f"🐳 {want} 컨테이너 이상: {c.status if c else '없음'}"))
    except Exception:  # noqa: BLE001
        pass
    try:
        await asyncio.to_thread(export.write, CFG.data_dir, CFG.hostjobs_dir, CFG.data_disk_path, MON, row, cs)
    except Exception:  # noqa: BLE001
        log.warning("대시보드용 상태 저장 실패", exc_info=True)
    locked = export.login_locked_at(CFG.dashboard_alert_path)
    if locked and f"dash:{locked}" not in STATE["seen"]:
        STATE["seen"].add(f"dash:{locked}")
        await send(ctx, f"🔐 대시보드 로그인 실패가 반복돼 {export.when(locked)} 에 잠갔어요. 본인이 아니라면 비밀번호를 바꾸세요")
    # 데이터 HDD: 사용률·온도는 1시간에 한 번, SMART 이상·정리 실패는 값이 바뀔 때만
    d = hoststat.disk(CFG.data_disk_path)
    if d and d[2] >= CFG.alert_disk_pct:
        checks.append(("hdd", f"💽 데이터 HDD {d[2]:.0f}% 사용"))
    s = hoststat.smart(CFG.hostjobs_dir)
    if (t := hoststat.temp_problem(s, CFG.alert_hdd_temp)):
        checks.append(("hdd-temp", t))
    once = hoststat.problems(s)
    now = time.time()
    for key, msg in checks:
        if now - STATE["alerts"].get(key, 0) >= 3600:
            STATE["alerts"][key] = now
            await send(ctx, f"🚨 <b>홈서버 경보</b>\n{msg}")
    for key, msg in once:
        if key not in STATE["seen"]:
            STATE["seen"].add(key)
            await send(ctx, f"🚨 <b>홈서버 경보</b>\n{msg}")


async def job_printer(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    cur = await printer.fetch()
    try:
        await asyncio.to_thread(printer.export, CFG.data_dir, cur)
    except Exception:  # noqa: BLE001
        log.warning("프린터 상태 저장 실패", exc_info=True)
    for msg in printer.events(STATE["printer"], cur):
        await send(ctx, msg)
    if cur.get("online"):  # 연결이 끊긴 동안 끝난 출력도 다시 붙으면 알린다
        STATE["printer"] = cur


async def job_hourly(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if STATE["hourly"]:
        await send(ctx, await report.server_report(MON), silent=CFG.hourly_silent)


async def job_brief(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    now = datetime.now(CFG.tz)
    off = is_offday(now.date())
    if ctx.job.data != ("off" if off else "work"):  # 08시 작업은 평일만, 10시 작업은 휴일만
        return
    for part in await report.morning_brief(GOOGLE, LLM_, MON, now, off):
        await send(ctx, part)


# ───────────────────────── 명령어 ─────────────────────────
HELP = """🤖 <b>홈봇 명령어</b>
/brief — 아침 브리핑 지금 받기
/status — 서버 상태 (전력·CPU·RAM·컨테이너)
/power — 24시간 시간대별 전력 그래프
/disk — 데이터 HDD 상태 (SMART·사용률)
/printer — 3D 프린터·복합기 상태
파일(PDF·JPG·PNG)이나 사진을 보내면 — 복합기 인쇄 (확인 후)
/weather — 날씨
/market — 시장 지표·뉴스
/today — 오늘·7일 일정
/mail — 간밤 메일
/hourly on|off — 매시 서버 리포트(CPU·RAM·디스크·컨테이너) 켜기/끄기
/id — 이 채팅의 chat_id"""


async def cmd_help(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.effective_message.reply_html(HELP)


async def cmd_id(u: Update, c: ContextTypes.DEFAULT_TYPE):  # 설정용: 누구에게나 응답
    await u.effective_message.reply_text(f"chat_id: {u.effective_chat.id}")


async def cmd_brief(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.effective_message.reply_text("브리핑 준비 중… ⏳")
    now = datetime.now(CFG.tz)
    for part in await report.morning_brief(GOOGLE, LLM_, MON, now, is_offday(now.date())):
        await send(c, part, chat_id=u.effective_chat.id)


async def cmd_status(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await send(c, await report.server_report(MON, "🖥 <b>현재 서버 상태</b>", power=True), chat_id=u.effective_chat.id)


async def cmd_power(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await send(c, report.power_chart(MON), chat_id=u.effective_chat.id)


async def cmd_disk(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await send(c, hoststat.block(CFG.hostjobs_dir, CFG.data_disk_path, report._bar), chat_id=u.effective_chat.id)


async def cmd_printer(u: Update, c: ContextTypes.DEFAULT_TYPE):
    blocks = []
    if printer.enabled():
        blocks.append(printer.block(await printer.fetch()))
    if mfp.enabled():
        blocks.append(await mfp.status_block())
    if not blocks:
        await u.effective_message.reply_text("프린터 설정(AD5M_*, MFP_HOST)이 .env 에 없어요")
        return
    await send(c, "\n\n".join(blocks), chat_id=u.effective_chat.id)


async def cmd_weather(u: Update, c: ContextTypes.DEFAULT_TYPE):
    w = await weather.fetch(CFG.data_go_kr_key, CFG.lat, CFG.lon, CFG.air_station, datetime.now(CFG.tz))
    await send(c, report.weather_block(w), chat_id=u.effective_chat.id)


async def cmd_market(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await send(c, await report.market_and_news(LLM_), chat_id=u.effective_chat.id)


async def cmd_today(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await send(c, await report.calendar_block(GOOGLE, datetime.now(CFG.tz)), chat_id=u.effective_chat.id)


async def cmd_mail(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await send(c, await report.mail_block(GOOGLE, LLM_, datetime.now(CFG.tz)), chat_id=u.effective_chat.id)


async def cmd_hourly(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if c.args and c.args[0].lower() in ("on", "off"):
        STATE["hourly"] = c.args[0].lower() == "on"
    await u.effective_message.reply_text(f"매시 서버 리포트: {'켜짐' if STATE['hourly'] else '꺼짐'}")


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    log.exception("handler error", exc_info=ctx.error)
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text(f"⚠️ 오류: {type(ctx.error).__name__}: {str(ctx.error)[:200]}")


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands([BotCommand(n, d) for n, d in [
        ("brief", "아침 브리핑"), ("status", "서버 상태"), ("power", "24시간 전력"), ("disk", "HDD 상태"),
        ("printer", "프린터 상태"),
        ("weather", "날씨"), ("market", "시장·뉴스"), ("today", "일정"), ("mail", "간밤 메일"),
        ("hourly", "매시 리포트 on/off"), ("help", "도움말")]])
    if CFG.chat_id:
        await app.bot.send_message(CFG.chat_id, "🤖 홈봇이 시작됐어요. /help", disable_notification=True)


def main() -> None:
    if not CFG.bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN 이 비어 있습니다 (.env 확인)")
    app = Application.builder().token(CFG.bot_token).post_init(post_init).build()

    app.add_handler(CommandHandler("id", cmd_id))
    if not CFG.chat_id:
        log.warning("TELEGRAM_CHAT_ID 미설정: 봇에게 /id 를 보내 chat_id 를 확인한 뒤 .env 에 넣고 재시작하세요")
        app.run_polling()
        return

    for name, fn in [("start", cmd_help), ("help", cmd_help), ("brief", cmd_brief), ("status", cmd_status),
                     ("power", cmd_power), ("disk", cmd_disk), ("printer", cmd_printer), ("weather", cmd_weather), ("market", cmd_market),
                     ("today", cmd_today), ("week", cmd_today), ("mail", cmd_mail), ("hourly", cmd_hourly)]:
        app.add_handler(CommandHandler(name, fn, filters=ONLY_ME if name in OWNER_COMMANDS else ALLOWED))
    if mfp.enabled():
        printbot.register(app, ALLOWED)
    app.add_error_handler(on_error)

    jq = app.job_queue
    jq.run_repeating(job_sample, interval=60, first=5, name="sample")
    if printer.enabled():
        jq.run_repeating(job_printer, interval=30, first=8, name="printer")
    now = datetime.now(CFG.tz)
    next_hour = (now + timedelta(hours=1)).replace(minute=0, second=5, microsecond=0)
    jq.run_repeating(job_hourly, interval=3600, first=next_hour, name="hourly")
    jq.run_daily(job_brief, dtime(*CFG.brief_workday, tzinfo=CFG.tz), data="work", name="brief-work")
    jq.run_daily(job_brief, dtime(*CFG.brief_offday, tzinfo=CFG.tz), data="off", name="brief-off")
    log.info("homebot started: rapl=%s google=%s llm=%s", MON.rapl.domains or MON.rapl.error,
             GOOGLE.available, LLM_.enabled)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
