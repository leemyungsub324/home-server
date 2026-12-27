"""텔레그램: 파일을 받으면 확인 버튼을 보여 주고, 누르면 복합기로 인쇄한다."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from . import mfp
from .config import CFG

log = logging.getLogger(__name__)
WORK = "/tmp/print"
MAX_PAGES, MAX_BYTES, MAX_PENDING = 20, 20 * 1024 * 1024, 5
TYPES = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
PENDING: dict[str, dict] = {}      # id → {"dir", "pages"}. 재시작하면 사라진다
LOCK = asyncio.Lock()              # 변환·전송은 한 번에 하나 (메모리)


def _drop(key: str) -> None:
    item = PENDING.pop(key, None)
    if item:
        shutil.rmtree(item["dir"], ignore_errors=True)


def _buttons(key: str) -> InlineKeyboardMarkup:
    item = PENDING[key]

    def row(field: str, choices: list[tuple[str, str]]) -> list[InlineKeyboardButton]:
        return [InlineKeyboardButton(("✅ " if item[field] == v else "") + label, callback_data=f"print:{key}:{v}")
                for v, label in choices]

    sizes = [("fit", "용지맞춤"), ("fill", "채우기")]
    if item["image"]:
        sizes += [("half", "1/2"), ("quarter", "1/4")]
    rows = [row("mode", sizes)]
    if item["pages"] > 1:
        rows.append(row("duplex", [("one", "단면"), ("two", "양면")]))
    rows.append(row("color", [("color", "🎨 컬러"), ("gray", "⚫ 흑백")]))
    rows.append([InlineKeyboardButton("🖨 인쇄", callback_data=f"print:{key}:go"),
                 InlineKeyboardButton("취소", callback_data=f"print:{key}:no")])
    return InlineKeyboardMarkup(rows)


# 버튼 값 → 바꿀 항목
FIELD = {"fit": "mode", "fill": "mode", "half": "mode", "quarter": "mode", "one": "duplex", "two": "duplex",
         "color": "color", "gray": "color"}


async def _prepare(item: dict) -> tuple[str, str]:
    """고른 설정대로 보낼 PDF 를 만든다. (파일, IPP sides)"""
    ready = os.path.join(item["dir"], "ready.pdf")
    if item["image"]:
        await asyncio.to_thread(mfp.image_to_pdf, item["src"], ready, item["mode"])
        return ready, "one-sided"
    flat = os.path.join(item["dir"], "flat.pdf")
    await mfp.flatten(item["src"], flat)
    sides = "one-sided"
    if item["duplex"] == "two" and item["pages"] > 1:      # 가로 문서는 짧은 변으로 넘긴다
        sides = "two-sided-short-edge" if await asyncio.to_thread(mfp.is_landscape, flat) else "two-sided-long-edge"
    await asyncio.to_thread(mfp.layout, flat, ready, item["mode"], sides)
    return ready, sides


async def on_file(u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
    msg = u.effective_message
    if msg.photo:
        source, ext, name = msg.photo[-1], ".jpg", "사진"
    else:
        source = msg.document
        ext, name = TYPES.get(source.mime_type or ""), source.file_name or "파일"
    if not ext:
        await msg.reply_text("PDF, JPG, PNG 만 인쇄할 수 있어요")
        return
    if (source.file_size or 0) > MAX_BYTES:
        await msg.reply_text("20MB 보다 큰 파일은 받을 수 없어요")
        return
    while len(PENDING) >= MAX_PENDING:
        _drop(next(iter(PENDING)))
    key = uuid.uuid4().hex[:12]
    folder = os.path.join(WORK, key)
    os.makedirs(folder)
    PENDING[key] = {"dir": folder, "pages": 0, "image": ext != ".pdf",
                    "mode": "fit", "duplex": "one", "color": "color"}
    try:
        original = os.path.join(folder, "in" + ext)
        await (await source.get_file()).download_to_drive(original)
        PENDING[key]["src"] = original
        if ext == ".pdf":
            pages = await asyncio.to_thread(mfp.page_count, original)
        else:                       # 읽을 수 있는 사진인지 여기서 확인
            await asyncio.to_thread(mfp.image_to_pdf, original, os.path.join(folder, "ready.pdf"))
            pages = 1
    except Exception:  # noqa: BLE001
        log.warning("인쇄 파일 읽기 실패", exc_info=True)
        _drop(key)
        await msg.reply_text("파일을 읽지 못했어요 (암호가 걸렸거나 손상된 파일일 수 있어요)")
        return
    if not 0 < pages <= MAX_PAGES:
        _drop(key)
        await msg.reply_text(f"{pages}쪽은 인쇄하지 않아요 (최대 {MAX_PAGES}쪽)")
        return
    PENDING[key]["pages"] = pages
    await msg.reply_text(f"🖨 {name} — {pages}쪽, A4. 설정을 고르고 인쇄를 눌러 주세요", reply_markup=_buttons(key))


async def on_button(u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
    q = u.callback_query
    if q.message is None or q.message.chat.id not in (CFG.chat_id, *CFG.family_chat_ids):
        return
    await q.answer()
    _, key, choice = q.data.split(":")
    item = PENDING.get(key)
    if item is None or not item["pages"]:
        await q.edit_message_text("만료된 요청이에요. 파일을 다시 보내 주세요")
        return
    if choice == "no":
        _drop(key)
        await q.edit_message_text("인쇄를 취소했어요")
        return
    if choice in FIELD:
        if item[FIELD[choice]] != choice:
            item[FIELD[choice]] = choice
            await q.edit_message_reply_markup(reply_markup=_buttons(key))
        return
    PENDING.pop(key)               # 두 번 눌러도 한 번만 인쇄
    color = item["color"] == "color"
    retry = False
    try:
        async with LOCK:
            await mfp.status()     # 꺼져 있으면 여기서 멈춘다 (대기열에 쌓지 않음)
            await q.edit_message_text("변환해서 보내는 중… ⏳")
            raster = os.path.join(item["dir"], "doc.pwg")
            ready, sides = await _prepare(item)
            await mfp.rasterize(ready, raster, color, sides)
            job_id = await mfp.submit(raster, color, sides)
            os.remove(raster)
        await q.edit_message_text(f"프린터로 보냈어요. {item['pages']}쪽 인쇄 중… 🖨")
        ok, why = await mfp.wait(job_id, limit=120 + 30 * item["pages"])
        await q.edit_message_text(f"✅ 인쇄 완료 ({item['pages']}쪽)" if ok else f"⚠️ 인쇄 실패: {why}")
    except mfp.Unreachable:
        retry = True
        PENDING[key] = item
        await q.edit_message_text("복합기가 꺼져 있거나 연결이 안 돼요. 켜고 1분쯤 뒤에 다시 눌러 주세요\n"
                                  "(전송 중에 끊겼다면 종이가 나왔는지 먼저 확인해 주세요)",
                                  reply_markup=_buttons(key))
    except mfp.Rejected as x:
        await q.edit_message_text(f"⚠️ 인쇄하지 못했어요: {str(x)[:200]}")
    except Exception:              # noqa: BLE001
        log.warning("인쇄 준비 실패", exc_info=True)
        await q.edit_message_text("⚠️ 이 파일은 변환하지 못했어요")
    finally:
        if not retry:
            shutil.rmtree(item["dir"], ignore_errors=True)


def register(app: Application, allowed) -> None:
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    app.add_handler(MessageHandler(allowed & (filters.PHOTO | filters.Document.ALL), on_file, block=False))
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^print:[0-9a-f]{12}:(fit|fill|half|quarter|one|two|color|gray|go|no)$", block=False))
