"""삼성 복합기: IPP 로 상태 조회, PDF·사진 인쇄. 서버의 CUPS 를 거치지 않고 프린터에 직접 보낸다."""
from __future__ import annotations

import asyncio
import os
import struct
from html import escape as e

import httpx

from .config import CFG

PRINT_JOB, VALIDATE_JOB, CANCEL_JOB, GET_JOB, GET_PRINTER = 0x0002, 0x0004, 0x0008, 0x0009, 0x000B
OPERATION, JOB, END = 0x01, 0x02, 0x03
INTEGER, ENUM, KEYWORD, URI, CHARSET, LANGUAGE, MIME, NAME = 0x21, 0x23, 0x44, 0x45, 0x47, 0x48, 0x49, 0x42
PWG = "image/pwg-raster"
# 작업 상태 (RFC 8011)
CANCELED, ABORTED, COMPLETED = 7, 8, 9
STATE = {3: "대기", 4: "인쇄 중", 5: "정지"}
REASON = {"media-empty": "용지 없음", "media-needed": "용지 필요", "media-jam": "용지 걸림", "cover-open": "덮개 열림",
          "door-open": "덮개 열림", "marker-supply-empty": "잉크 없음", "marker-supply-low": "잉크 부족",
          "input-tray-missing": "용지함 없음", "output-area-full": "배출함 가득 참"}
COLOR = {"cyan": "청록", "magenta": "자홍", "yellow": "노랑", "black": "검정"}


class Unreachable(Exception):
    """전원이 꺼졌거나 네트워크에서 안 보임."""


class Rejected(Exception):
    """프린터가 요청을 거절함."""


def enabled() -> bool:
    return bool(CFG.mfp_host)


# ───────────────────────── IPP 인코딩 ─────────────────────────
def _attr(tag: int, name: str, value) -> bytes:
    raw = struct.pack(">i", value) if tag in (INTEGER, ENUM) else value.encode()
    n = name.encode()
    return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(raw)) + raw


def encode(op: int, operation: list[tuple], job: list[tuple] = ()) -> bytes:
    head = [(CHARSET, "attributes-charset", "utf-8"), (LANGUAGE, "attributes-natural-language", "en"),
            (URI, "printer-uri", f"ipp://{CFG.mfp_host}/ipp/print")]
    out = struct.pack(">HHI", 0x0200, op, 1) + bytes([OPERATION]) + b"".join(_attr(*a) for a in head + operation)
    if job:
        out += bytes([JOB]) + b"".join(a if isinstance(a, bytes) else _attr(*a) for a in job)
    return out + bytes([END])


def decode(data: bytes) -> tuple[int, dict[str, list]]:
    """(상태 코드, 속성 이름 → 값 목록)."""
    status = struct.unpack(">H", data[2:4])[0]
    attrs: dict[str, list] = {}
    i, name = 8, ""
    while i < len(data):
        tag = data[i]
        i += 1
        if tag == END:
            break
        if tag < 0x10:          # 그룹 구분자
            continue
        n = struct.unpack(">H", data[i:i + 2])[0]
        i += 2
        if n:
            name = data[i:i + n].decode("utf-8", "replace")
        i += n
        v = struct.unpack(">H", data[i:i + 2])[0]
        i += 2
        raw = data[i:i + v]
        i += v
        if tag in (INTEGER, ENUM) and v == 4:
            value = struct.unpack(">i", raw)[0]
        else:
            value = raw.decode("utf-8", "replace")
        attrs.setdefault(name, []).append(value)
    return status, attrs


async def call(body: bytes, timeout: float = 8) -> dict[str, list]:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=8), trust_env=False) as c:
            r = await c.post(f"http://{CFG.mfp_host}:631/ipp/print", content=body,
                             headers={"Content-Type": "application/ipp"})
        r.raise_for_status()
        status, attrs = decode(r.content)
    except (httpx.HTTPError, struct.error, IndexError) as x:
        raise Unreachable(type(x).__name__) from x
    if status >= 0x0100:        # 0x0000~0x00ff 는 성공
        raise Rejected(f"0x{status:04x}")
    return attrs


# ───────────────────────── 상태 ─────────────────────────
async def status() -> dict[str, list]:
    wanted = ["printer-state", "printer-state-reasons", "marker-names", "marker-levels"]
    ops = [(KEYWORD, "requested-attributes", wanted[0])] + [(KEYWORD, "", w) for w in wanted[1:]]
    return await call(encode(GET_PRINTER, ops))


def reasons(attrs: dict) -> list[str]:
    out = []
    for r in attrs.get("printer-state-reasons", []):
        key = r.rsplit("-", 1)[0] if r.endswith(("-error", "-warning", "-report")) else r
        if key in REASON:
            out.append(REASON[key])
    return out


def block(attrs: dict | None) -> str:
    if attrs is None:
        return "🖨 <b>복합기</b>  꺼짐 또는 연결 안 됨"
    state = (attrs.get("printer-state") or [0])[0]
    lines = [f"🖨 <b>복합기</b>  {STATE.get(state, '알 수 없음')}"]
    ink = [f"{COLOR.get(n.split()[0], e(n))} {lv}%" for n, lv in
           zip(attrs.get("marker-names", []), attrs.get("marker-levels", [])) if isinstance(lv, int) and lv >= 0]
    if ink:
        lines.append("잉크  " + " · ".join(ink))
    lines += [f"⚠️ {r}" for r in reasons(attrs)]
    return "\n".join(lines)


async def status_block() -> str:
    try:
        return block(await status())
    except (Unreachable, Rejected):
        return block(None)


# ───────────────────────── 변환 ─────────────────────────
def page_count(path: str) -> int:
    from pypdf import PdfReader
    return len(PdfReader(path).pages)


# A4 (PDF 포인트)와 프린터가 못 찍는 가장자리(약 3mm)
A4_W, A4_H, MARGIN = 595.28, 841.89, 8.5


def image_to_pdf(src: str, dst: str, mode: str = "fit") -> None:
    """사진 한 장 → A4(300dpi) 한 쪽.
    fit: 잘림 없이 맞춤 / fill: 종이를 채우고 넘치는 부분은 자름 / half·quarter: 위쪽 1/2, 왼쪽 위 1/4 크기."""
    from PIL import Image, ImageOps
    W, H, edge = 2480, 3508, 60
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):       # 투명한 부분은 흰 종이
            im = im.convert("RGBA")
            white = Image.new("RGBA", im.size, "white")
            im = Image.alpha_composite(white, im)
        im = im.convert("RGB")
        cw, ch = {"half": (W, H // 2), "quarter": (W // 2, H // 2)}.get(mode, (W, H))
        if (im.width > im.height) != (cw > ch):  # 칸 방향에 맞춰 돌린다
            im = im.rotate(90, expand=True)
        page = Image.new("RGB", (W, H), "white")
        if mode == "fill":
            page.paste(ImageOps.fit(im, (W, H)), (0, 0))
        else:
            box = ImageOps.contain(im, (cw - 2 * edge, ch - 2 * edge))
            page.paste(box, ((cw - box.width) // 2, (ch - box.height) // 2))
        page.save(dst, "PDF", resolution=300)


def print_order(pages: int, duplex: bool) -> list[int | None]:
    """보내는 순서. 인쇄면이 위로 쌓이므로 마지막 쪽부터 보내야 1쪽이 맨 위에 온다.
    양면은 쪽수가 홀수면 빈 면(None)을 더해 짝을 맞춘다."""
    seq: list[int | None] = list(range(pages))
    if duplex and pages % 2:
        seq.append(None)
    return seq[::-1]


def is_landscape(pdf: str) -> bool:
    from pypdf import PdfReader
    page = PdfReader(pdf).pages[0]
    w, h = float(page.cropbox.width), float(page.cropbox.height)
    return (w > h) != (page.rotation % 180 == 90)


def layout(src: str, dst: str, mode: str, sides: str) -> None:
    """각 쪽을 세로 A4 에 올리고 인쇄 순서대로 다시 묶는다."""
    from pypdf import PdfWriter, Transformation
    source, writer = PdfWriter(clone_from=src), PdfWriter()  # 원본도 writer 로 열어야 회전을 적용할 수 있다
    duplex = sides != "one-sided"
    for n, index in enumerate(print_order(len(source.pages), duplex)):
        out = writer.add_blank_page(A4_W, A4_H)
        if index is not None:
            page = source.pages[index]
            page.transfer_rotation_to_content()
            box = page.cropbox
            w, h = float(box.width), float(box.height)
            t = Transformation().translate(-float(box.left), -float(box.bottom))
            if w > h:                             # 가로 문서는 돌려서
                t, w, h = t.rotate(90).translate(h, 0), h, w
            if mode == "fill":
                k = max(A4_W / w, A4_H / h)
            else:
                k = min((A4_W - 2 * MARGIN) / w, (A4_H - 2 * MARGIN) / h)
            out.merge_transformed_page(page, t.scale(k).translate((A4_W - w * k) / 2, (A4_H - h * k) / 2))
        # 이 프린터는 긴 변 양면일 때 뒷면을 180도 돌려 보내야 한다 (pwg-raster-document-sheet-back=rotated)
        if sides == "two-sided-long-edge" and n % 2:
            out.rotate(180)
    with open(dst, "wb") as f:
        writer.write(f)


async def _gs(args: list[str]) -> None:
    proc = await asyncio.create_subprocess_exec(
        "gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        log, _ = await asyncio.wait_for(proc.communicate(), 180)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise Rejected("변환 시간 초과") from None
    if proc.returncode != 0:
        raise Rejected("PDF 변환 실패: " + log.decode("utf-8", "replace")[-150:])


async def flatten(pdf: str, out: str) -> None:
    """입력란·주석을 본문에 합친다 (다시 배치해도 채운 내용이 사라지지 않게)."""
    await _gs(["-sDEVICE=pdfwrite", "-dPreserveAnnots=false", f"-sOutputFile={out}", pdf])


async def rasterize(pdf: str, out: str, color: bool, sides: str = "one-sided") -> None:
    """PDF → PWG raster (A4, 300dpi)."""
    duplex = [] if sides == "one-sided" else ["-dDuplex", f"-dTumble={'true' if 'short' in sides else 'false'}"]
    await _gs(["-sDEVICE=pwgraster", "-r300", "-sPAPERSIZE=a4", "-dFIXEDMEDIA", "-dPDFFitPage",
               f"-dcupsColorSpace={19 if color else 18}", "-dcupsBitsPerColor=8", *duplex, f"-sOutputFile={out}", pdf])


async def prepare(item: dict) -> tuple[str, str]:
    """고른 설정대로 보낼 PDF 를 만든다. (파일, IPP sides)"""
    ready = os.path.join(item["dir"], "ready.pdf")
    if item["image"]:
        await asyncio.to_thread(image_to_pdf, item["src"], ready, item["mode"])
        return ready, "one-sided"
    flat = os.path.join(item["dir"], "flat.pdf")
    await flatten(item["src"], flat)
    sides = "one-sided"
    if item["duplex"] == "two" and item["pages"] > 1:      # 가로 문서는 짧은 변으로 넘긴다
        sides = "two-sided-short-edge" if await asyncio.to_thread(is_landscape, flat) else "two-sided-long-edge"
    await asyncio.to_thread(layout, flat, ready, item["mode"], sides)
    return ready, sides


# ───────────────────────── 인쇄 ─────────────────────────
def job_request(op: int, color: bool, sides: str = "one-sided") -> bytes:
    return encode(op,
                  [(NAME, "requesting-user-name", "homebot"), (NAME, "job-name", "homebot"),
                   (MIME, "document-format", PWG)],
                  [(KEYWORD, "sides", sides), (KEYWORD, "print-color-mode", "color" if color else "monochrome")])


async def submit(raster: str, color: bool, sides: str = "one-sided") -> int:
    with open(raster, "rb") as f:
        data = f.read()
    attrs = await call(job_request(PRINT_JOB, color, sides) + data, timeout=180)
    return attrs["job-id"][0]


async def wait(job_id: int, limit: float = 300, every: float = 5) -> tuple[bool, str]:
    """끝날 때까지 기다린다. 안 끝나면 취소해서, 나중에 켰을 때 갑자기 나오지 않게 한다."""
    who = [(INTEGER, "job-id", job_id), (NAME, "requesting-user-name", "homebot")]
    problem = ""
    for _ in range(int(limit / every)):
        await asyncio.sleep(every)
        try:
            state = (await call(encode(GET_JOB, who))).get("job-state", [0])[0]
            problem = ", ".join(reasons(await status()))
        except (Unreachable, Rejected):
            problem = "연결이 끊겼어요"
            continue
        if state == COMPLETED:
            return True, ""
        if state in (CANCELED, ABORTED):
            return False, problem or "프린터가 작업을 중단했어요"
    try:
        await call(encode(CANCEL_JOB, who))
    except (Unreachable, Rejected):
        return False, f"{problem or '응답 없음'} (취소도 못 했어요. 프린터 화면을 확인해 주세요)"
    return False, f"{problem or '시간 초과'} (작업은 취소했어요)"
