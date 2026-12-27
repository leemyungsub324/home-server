"""집 안에서만 쓰는 인쇄 웹페이지 (로그인 없음). 인터넷에 공개하지 않는다.

막는 것: 사설망이 아닌 접속, 다른 웹사이트가 가족의 브라우저를 시켜 보내는 요청(전용 헤더),
도메인을 사설 주소로 돌리는 공격(Host 검사).
"""
from __future__ import annotations

import asyncio
import base64
import glob
import ipaddress
import logging
import os
import shutil
import time
import uuid

from aiohttp import web
from pypdf import PdfReader, PdfWriter

from . import compose, mfp
from .compose import Invalid, Options

log = logging.getLogger("printweb")
WORK = "/tmp/web"
MAX_PAGES, MAX_BYTES, MAX_FILES, MAX_JOBS, PREVIEW = 100, 20 * 1024 * 1024, 5, 30, 12
PAGE = os.path.join(os.path.dirname(__file__), "printweb.html")
NETS = [ipaddress.ip_network(n) for n in
        ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "100.64.0.0/10")]   # 마지막은 Tailscale
FILES: dict[str, dict] = {}     # id → {"dir", "pdf", "name", "pages"}
JOBS: dict[str, dict] = {}      # id → 작업 (오래된 것부터)
ACTIVE = ("waiting", "converting", "printing")
LOCK = asyncio.Lock()           # 변환은 한 번에 하나 (메모리)


def private(ip: str | None) -> bool:
    try:
        return any(ipaddress.ip_address(ip) in n for n in NETS)
    except ValueError:
        return False


def local_host(host: str) -> bool:
    name = host.rsplit(":", 1)[0].lower()
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return "." not in name or name.endswith((".local", ".ts.net"))


def fail(message: str, status: int = 400):
    return web.json_response({"error": message}, status=status)


@web.middleware
async def guard(request, handler):
    if not private(request.remote) or not local_host(request.host):
        return fail("집 안 네트워크에서만 쓸 수 있어요", 403)
    if request.method == "POST" and request.headers.get("X-Print") != "1":
        return fail("forbidden", 403)
    try:
        resp = await handler(request)
    except Invalid as x:
        resp = fail(str(x))
    except mfp.Unreachable:
        resp = fail("복합기가 꺼져 있어요. 켜고 1분쯤 뒤에 다시 눌러 주세요", 503)
    except mfp.Rejected as x:
        resp = fail(f"처리하지 못했어요: {str(x)[:200]}")
    except web.HTTPException:
        raise
    except Exception:  # noqa: BLE001
        log.warning("요청 처리 실패", exc_info=True)
        resp = fail("파일을 변환하지 못했어요 (암호가 걸렸거나 손상된 파일일 수 있어요)")
    resp.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"})
    return resp


# ───────────────────────── 파일 ─────────────────────────
def _image_pdf(src: str, dst: str) -> None:
    from PIL import Image, ImageOps
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGBA")
        white = Image.new("RGBA", im.size, "white")
        im = Image.alpha_composite(white, im).convert("RGB")
        long = max(im.size)
        im.save(dst, "PDF", resolution=long / 11.69)      # 긴 변이 A4 긴 변 크기


def _trim_files() -> None:
    busy = {j["file"] for j in JOBS.values() if j["state"] in ACTIVE}
    for key in [k for k in FILES if k not in busy][:max(0, len(FILES) - MAX_FILES + 1)]:
        shutil.rmtree(FILES.pop(key)["dir"], ignore_errors=True)


async def upload(request):
    """여러 파일을 골라도 한 문서로 합친다."""
    form = await request.post()
    fields = [f for f in form.getall("file", []) if isinstance(f, web.FileField)]
    if not fields:
        return fail("파일을 골라 주세요")
    _trim_files()
    key = uuid.uuid4().hex[:12]
    folder = os.path.join(WORK, key)
    os.makedirs(folder)
    try:
        async with LOCK:
            merged = PdfWriter()
            for n, field in enumerate(fields):
                head = field.file.read(8)
                field.file.seek(0)
                ext = (".pdf" if head.startswith(b"%PDF") else ".jpg" if head.startswith(b"\xff\xd8")
                       else ".png" if head.startswith(b"\x89PNG") else "")
                if not ext:
                    raise Invalid("PDF, JPG, PNG 만 인쇄할 수 있어요")
                raw, part = os.path.join(folder, f"{n}{ext}"), os.path.join(folder, f"{n}.part.pdf")
                with open(raw, "wb") as f:
                    shutil.copyfileobj(field.file, f)
                if ext == ".pdf":
                    await mfp.flatten(raw, part)
                else:
                    await asyncio.to_thread(_image_pdf, raw, part)
                merged.append(PdfReader(part))
                os.remove(raw)
                if len(merged.pages) > MAX_PAGES:
                    raise Invalid(f"모두 합쳐 {MAX_PAGES}쪽까지만 돼요")
            pdf = os.path.join(folder, "doc.pdf")
            merged.write(pdf)
            for part in glob.glob(os.path.join(folder, "*.part.pdf")):
                os.remove(part)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    name = fields[0].filename + (f" 외 {len(fields) - 1}개" if len(fields) > 1 else "")
    FILES[key] = {"dir": folder, "pdf": pdf, "name": name[:80], "pages": len(merged.pages)}
    return web.json_response({"id": key, "name": FILES[key]["name"], "pages": len(merged.pages)})


async def _body(request) -> tuple[str, dict, Options]:
    data = await request.json()
    item = FILES.get(str(data.get("id", "")))
    if item is None:
        raise Invalid("파일이 만료됐어요. 다시 골라 주세요")
    return str(data["id"]), item, Options.parse(data)


async def preview(request):
    key, item, o = await _body(request)
    async with LOCK:
        sheets = os.path.join(item["dir"], "preview.pdf")
        sides = await asyncio.to_thread(compose.build, item["pdf"], sheets, o)
        for old in glob.glob(os.path.join(item["dir"], "pv-*.png")):
            os.remove(old)
        device = "png16m" if o.color == "color" else "pnggray"
        await mfp._gs([f"-sDEVICE={device}", "-r40", f"-dLastPage={min(sides, PREVIEW)}",
                       "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
                       f"-sOutputFile={os.path.join(item['dir'], 'pv-%03d.png')}", sheets])
        images = []
        for path in sorted(glob.glob(os.path.join(item["dir"], "pv-*.png"))):
            with open(path, "rb") as f:
                images.append("data:image/png;base64," + base64.b64encode(f.read()).decode())
    total = len(compose.sequence(sides, o))
    paper = (total + 1) // 2 if o.duplex != "one" else total
    return web.json_response({"images": images, "sides": sides, "paper": paper})


# ───────────────────────── 대기열 ─────────────────────────
def public(key: str, j: dict) -> dict:
    return {"id": key, "name": j["name"], "state": j["state"], "text": j["text"], "info": j["info"], "at": j["at"]}


async def _run(key: str) -> None:
    j = JOBS[key]
    item, o = FILES.get(j["file"]), j["options"]
    try:
        async with LOCK:
            if j["state"] == "canceled":
                return
            if item is None:
                raise Invalid("파일이 만료됐어요")
            j.update(state="converting", text="변환 중…")
            sheets, ready, raster = (os.path.join(item["dir"], f"{key}.{n}") for n in ("sheets.pdf", "pdf", "pwg"))
            try:
                await asyncio.to_thread(compose.build, item["pdf"], sheets, o)
                await asyncio.to_thread(compose.arrange, sheets, ready, o)
                await compose.rasterize(ready, raster, o)
                await mfp.status()
                if j["state"] == "canceled":
                    return
                with open(raster, "rb") as f:
                    data = f.read()
                answer = await mfp.call(compose.job_request(mfp.PRINT_JOB, o, j["name"]) + data, timeout=300)
                j["printer_job"] = answer["job-id"][0]
            finally:
                for path in (sheets, ready, raster):
                    if os.path.exists(path):
                        os.remove(path)
        if j["state"] == "canceled":            # 보내는 사이에 취소를 누름
            await _cancel_on_printer(j["printer_job"])
            return
        j.update(state="printing", text="인쇄 중…")
        ok, why = await mfp.wait(j["printer_job"], limit=180 + 40 * j["sides"])
        if j["state"] != "canceled":
            j.update(state="done" if ok else "failed", text="완료" if ok else why)
    except mfp.Unreachable:
        j.update(state="failed", text="복합기와 연결이 끊겼어요. 종이가 나왔는지 확인해 주세요")
    except (Invalid, mfp.Rejected) as x:
        j.update(state="failed", text=str(x)[:200])
    except Exception:  # noqa: BLE001
        log.warning("인쇄 작업 실패", exc_info=True)
        j.update(state="failed", text="변환하지 못했어요")


async def _cancel_on_printer(job_id: int) -> None:
    await mfp.call(mfp.encode(mfp.CANCEL_JOB, [(mfp.INTEGER, "job-id", job_id),
                                               (mfp.NAME, "requesting-user-name", "homeweb")]))


def _start(app, file_key: str, item: dict, o: Options, sides: int) -> str:
    for old in [k for k, j in JOBS.items() if j["state"] not in ACTIVE][:max(0, len(JOBS) - MAX_JOBS + 1)]:
        del JOBS[old]
    if sum(j["state"] in ACTIVE for j in JOBS.values()) >= MAX_FILES:
        raise Invalid("대기 중인 작업이 너무 많아요")
    key = uuid.uuid4().hex[:12]
    paper, color = compose.PAPERS[o.paper][0], "컬러" if o.color == "color" else "흑백"
    info = f"{paper} · {color} · {'양면' if o.duplex != 'one' else '단면'} · {o.copies}부 · {sides}면"
    JOBS[key] = {"file": file_key, "name": item["name"], "options": o, "sides": sides, "info": info,
                 "state": "waiting", "text": "대기 중", "at": time.strftime("%H:%M")}
    task = asyncio.create_task(_run(key))
    app["tasks"].add(task)
    task.add_done_callback(app["tasks"].discard)
    return key


async def print_(request):
    key, item, o = await _body(request)
    await mfp.status()                  # 꺼져 있으면 대기열에 넣지 않는다
    async with LOCK:
        sheets = os.path.join(item["dir"], "check.pdf")
        sides = await asyncio.to_thread(compose.build, item["pdf"], sheets, o)
        total = len(compose.sequence(sides, o))
        os.remove(sheets)
    limit = compose.MAX_SIDES_HIGH if o.quality == "high" else compose.MAX_SIDES
    if total > limit:
        raise Invalid(f"모두 {total}면이에요. 한 번에 {limit}면까지예요")
    return web.json_response({"job": _start(request.app, key, item, o, total)})


async def jobs(request):
    return web.json_response({"jobs": [public(k, j) for k, j in reversed(JOBS.items())]})


async def cancel(request):
    j = JOBS.get(request.match_info["id"])
    if j is None or j["state"] not in ACTIVE:
        return fail("취소할 작업이 없어요")
    was = j["state"]
    j.update(state="canceled", text="취소함")
    if was == "printing":
        await _cancel_on_printer(j["printer_job"])
    return web.json_response({})


async def again(request):
    j = JOBS.get(request.match_info["id"])
    if j is None or j["file"] not in FILES:
        return fail("파일이 만료됐어요. 다시 골라 주세요")
    await mfp.status()
    return web.json_response({"job": _start(request.app, j["file"], FILES[j["file"]], j["options"], j["sides"])})


async def index(request):
    return web.FileResponse(PAGE)


async def status(request):
    text = (await mfp.status_block()).replace("<b>", "").replace("</b>", "")
    return web.json_response({"text": text, "papers": {k: v[0] for k, v in compose.PAPERS.items()},
                              "media": {k: v[0] for k, v in compose.MEDIA.items()}})


def create_app() -> web.Application:
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    FILES.clear()
    JOBS.clear()
    app = web.Application(middlewares=[guard], client_max_size=MAX_BYTES + 64 * 1024)
    app["tasks"] = set()
    app.add_routes([web.get("/", index), web.get("/api/status", status), web.get("/api/jobs", jobs),
                    web.post("/api/upload", upload), web.post("/api/preview", preview), web.post("/api/print", print_),
                    web.post("/api/jobs/{id}/cancel", cancel), web.post("/api/jobs/{id}/again", again)])
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not mfp.enabled():
        raise SystemExit("MFP_HOST 가 .env 에 없습니다")
    web.run_app(create_app(), port=8631, access_log=None)


if __name__ == "__main__":
    main()
