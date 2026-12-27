"""웹 인쇄용 배치: 용지·방향·모아찍기·여백·배율·쪽 선택·매수·양면. (봇은 mfp.layout 을 그대로 쓴다)"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from pypdf import PdfWriter, Transformation

from . import mfp

MM = 72 / 25.4
# 이름 → (화면 표시, 가로 mm, 세로 mm). 프린터가 지원한다고 알려준 크기 중 자주 쓰는 것
PAPERS = {"a4": ("A4", 210, 297), "a5": ("A5", 148, 210), "a6": ("A6", 105, 148), "b5": ("B5 (JIS)", 182, 257),
          "letter": ("Letter", 215.9, 279.4), "legal": ("Legal", 215.9, 355.6), "4x6": ("4×6 사진", 101.6, 152.4),
          "5x7": ("5×7 사진", 127, 177.8), "hagaki": ("엽서", 100, 148)}
MEDIA = {"plain": ("일반 용지", "stationery"), "photo": ("광택 인화지", "photographic-glossy"),
         "glossy": ("광택 특수지", "com.hp-specialty-glossy"), "matte": ("무광 브로슈어지", "com.hp-matte-brochure")}
QUALITY = {"draft": 3, "normal": 4, "high": 5}
GRID = {1: (1, 1), 2: (1, 2), 4: (2, 2), 6: (2, 3), 9: (3, 3), 16: (4, 4)}   # 세로 종이의 (열, 행)
MAX_SIDES, MAX_SIDES_HIGH = 60, 10


class Invalid(ValueError):
    """설정이 잘못됨 (사용자에게 그대로 보여준다)."""


@dataclass
class Options:
    paper: str = "a4"
    orientation: str = "auto"      # auto | portrait | landscape
    nup: int = 1
    border: bool = False           # 모아찍기 칸 테두리
    margin: float = 3              # mm, 0 이면 테두리 없이
    scale: str = "fit"             # fit | fill | actual | custom
    percent: int = 100
    pages: str = "all"             # all | odd | even | "1-3,5"
    copies: int = 1
    collate: bool = True
    duplex: str = "one"            # one | long | short
    order: str = "first-top"       # first-top | last-top
    color: str = "color"           # color | gray
    quality: str = "normal"
    media: str = "plain"

    @classmethod
    def parse(cls, data: dict) -> "Options":
        o = cls()
        try:
            for name, default in vars(o).items():
                if name not in data:
                    continue
                v = data[name]
                if isinstance(default, bool):
                    v = str(v).lower() in ("1", "true", "on")
                elif name in ("nup", "copies", "percent"):
                    v = int(v)
                elif name == "margin":
                    v = float(v)
                else:
                    v = str(v).strip()
                setattr(o, name, v)
        except (TypeError, ValueError):
            raise Invalid("숫자 설정을 확인해 주세요") from None
        ok = (o.paper in PAPERS and o.orientation in ("auto", "portrait", "landscape") and o.nup in GRID
              and 0 <= o.margin <= 40 and o.scale in ("fit", "fill", "actual", "custom") and 10 <= o.percent <= 400
              and 1 <= o.copies <= 99 and o.duplex in ("one", "long", "short") and o.order in ("first-top", "last-top")
              and o.color in ("color", "gray") and o.quality in QUALITY and o.media in MEDIA)
        if not ok:
            raise Invalid("설정 값이 범위를 벗어났어요")
        return o

    @property
    def sides(self) -> str:
        return {"one": "one-sided", "long": "two-sided-long-edge", "short": "two-sided-short-edge"}[self.duplex]

    @property
    def paper_pt(self) -> tuple[float, float]:
        _, w, h = PAPERS[self.paper]
        return w * MM, h * MM


def select(spec: str, total: int) -> list[int]:
    """쪽 선택 → 0부터 시작하는 번호."""
    if spec in ("", "all"):
        return list(range(total))
    if spec in ("odd", "even"):
        return list(range(0 if spec == "odd" else 1, total, 2))
    out: list[int] = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        lo, dash, hi = part.partition("-")
        try:
            a = int(lo) if lo else 1
            b = (int(hi) if hi else total) if dash else a
        except ValueError:
            raise Invalid(f"쪽 범위를 이해하지 못했어요: {part[:20]}") from None
        if not 1 <= a <= b <= total:
            raise Invalid(f"쪽 범위는 1~{total} 안에서 적어 주세요")
        out.extend(range(a - 1, b))
    if not out:
        raise Invalid("인쇄할 쪽이 없어요")
    return out


def _cells(o: Options, landscape: bool):
    """종이 방향에 따른 (종이 가로, 세로, 칸 목록[(x, y, w, h)]). 왼쪽 위부터."""
    W, H = o.paper_pt
    cols, rows = GRID[o.nup]
    if landscape:
        W, H, cols, rows = H, W, rows, cols
    m = o.margin * MM
    gap = 2 * MM if o.nup > 1 else 0
    cw, ch = (W - 2 * m - gap * (cols - 1)) / cols, (H - 2 * m - gap * (rows - 1)) / rows
    return W, H, [(m + c * (cw + gap), H - m - (r + 1) * ch - r * gap, cw, ch)
                  for r in range(rows) for c in range(cols)]


def _scale(o: Options, w: float, h: float, cw: float, ch: float) -> float:
    if o.scale == "fit":
        return min(cw / w, ch / h)
    if o.scale == "fill":
        return max(cw / w, ch / h)
    return 1.0 if o.scale == "actual" else o.percent / 100


def build(src: str, dst: str, o: Options) -> int:
    """읽는 순서대로 '면'을 만든다 (미리보기에 쓰는 모습 그대로). 면 수를 돌려준다."""
    source, writer = PdfWriter(clone_from=src), PdfWriter()
    chosen = select(o.pages, len(source.pages))
    pages = []
    for i in chosen:
        page = source.pages[i]
        page.transfer_rotation_to_content()
        pages.append(page)
    sides = (len(pages) + o.nup - 1) // o.nup
    if sides > MAX_SIDES:
        raise Invalid(f"{sides}면은 너무 많아요 (최대 {MAX_SIDES}면). 쪽 범위나 모아찍기를 바꿔 주세요")
    for start in range(0, len(pages), o.nup):
        group = pages[start:start + o.nup]
        if o.orientation == "auto":       # 첫 쪽이 더 크게 나오는 방향
            box = group[0].cropbox
            w, h = float(box.width), float(box.height)

            def best(land: bool) -> float:
                _, _, cw, ch = _cells(o, land)[2][0]
                return min(cw / w, ch / h)
            landscape = best(True) > best(False) + 1e-6
        else:
            landscape = o.orientation == "landscape"
        W, H, cells = _cells(o, landscape)
        out = writer.add_blank_page(W, H)
        for page, (x, y, cw, ch) in zip(group, cells):
            box = page.cropbox
            left, bottom, w, h = float(box.left), float(box.bottom), float(box.width), float(box.height)
            k = _scale(o, w, h, cw, ch)
            dx, dy = x + (cw - w * k) / 2, y + (ch - h * k) / 2
            # 칸을 넘는 부분은 잘라낸다
            x0, y0 = max(left, left + (x - dx) / k), max(bottom, bottom + (y - dy) / k)
            x1, y1 = min(left + w, left + (x + cw - dx) / k), min(bottom + h, bottom + (y + ch - dy) / k)
            page.trimbox.lower_left, page.trimbox.upper_right = (x0, y0), (x1, y1)
            out.merge_transformed_page(
                page, Transformation().translate(-left, -bottom).scale(k).translate(dx, dy))
        if o.border and o.nup > 1:
            _draw_frames(writer, out, cells[:len(group)])
    with open(dst, "wb") as f:
        writer.write(f)
    return sides


def _draw_frames(writer: PdfWriter, page, cells) -> None:
    from pypdf.generic import DecodedStreamObject
    frame = PdfWriter()
    blank = frame.add_blank_page(page.mediabox.width, page.mediabox.height)
    stream = DecodedStreamObject()
    stream.set_data(("q 0.5 G 0.5 w " + " ".join(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re S" for x, y, w, h in cells)
                     + " Q").encode())
    blank.replace_contents(stream)
    page.merge_page(blank)


def sequence(count: int, o: Options) -> list[int | None]:
    """프린터에 보내는 면 순서 (None = 빈 면). 인쇄면이 위로 쌓인다."""
    duplex = o.duplex != "one"
    one = list(range(count))
    if duplex and count % 2:
        one.append(None)
    if o.collate:                       # 1,2,3 · 1,2,3
        seq = one * o.copies
    else:                               # 1,1 · 2,2 (양면은 앞뒤 한 장 단위)
        step = 2 if duplex else 1
        seq = [p for i in range(0, len(one), step) for _ in range(o.copies) for p in one[i:i + step]]
    # 1쪽이 맨 위: 마지막 면부터 보낸다. 마지막 쪽이 맨 위: 읽는 순서대로 보낸다
    return seq[::-1] if o.order == "first-top" else seq


def arrange(sheets: str, dst: str, o: Options) -> int:
    """인쇄 순서·방향으로 다시 묶는다. 보내는 면 수를 돌려준다."""
    source = PdfWriter(clone_from=sheets)
    seq = sequence(len(source.pages), o)
    limit = MAX_SIDES_HIGH if o.quality == "high" else MAX_SIDES
    if len(seq) > limit:
        raise Invalid(f"모두 {len(seq)}면이에요. {'고품질은' if o.quality == 'high' else ''} 한 번에 {limit}면까지예요")
    writer = PdfWriter()
    W, H = o.paper_pt
    for n, index in enumerate(seq):
        if index is None:
            writer.add_blank_page(W, H)
            continue
        out = writer.add_page(source.pages[index])
        turn = 90 if out.mediabox.width > out.mediabox.height else 0   # 프린터에는 세로로
        if o.duplex == "long" and n % 2:      # 이 프린터는 긴 변 양면의 뒷면을 180도 돌려 보내야 한다
            turn += 180
        if turn:
            out.rotate(turn)
    with open(dst, "wb") as f:
        writer.write(f)
    return len(seq)


# ───────────────────────── IPP ─────────────────────────
def _member(name: str, tag: int, raw: bytes) -> bytes:
    def part(t: int, value: bytes) -> bytes:
        return struct.pack(">BH", t, 0) + struct.pack(">H", len(value)) + value
    return part(0x4A, name.encode()) + part(tag, raw)


def media_col(o: Options) -> bytes:
    _, w, h = PAPERS[o.paper]
    num = lambda v: struct.pack(">i", v)          # noqa: E731
    size = _member("x-dimension", 0x21, num(round(w * 100))) + _member("y-dimension", 0x21, num(round(h * 100)))
    end = struct.pack(">BHH", 0x37, 0, 0)
    edge = 0 if o.margin == 0 else 296
    body = _member("media-size", 0x34, b"") + size + end
    for side in ("top", "bottom", "left", "right"):
        body += _member(f"media-{side}-margin", 0x21, num(edge))
    body += _member("media-type", 0x44, MEDIA[o.media][1].encode())
    name = b"media-col"
    return struct.pack(">BH", 0x34, len(name)) + name + struct.pack(">H", 0) + body + end


def job_request(op: int, o: Options, title: str) -> bytes:
    return mfp.encode(op,
                      [(mfp.NAME, "requesting-user-name", "homeweb"), (mfp.NAME, "job-name", title[:60]),
                       (mfp.MIME, "document-format", mfp.PWG)],
                      [(mfp.KEYWORD, "sides", o.sides),
                       (mfp.KEYWORD, "print-color-mode", "color" if o.color == "color" else "monochrome"),
                       (mfp.ENUM, "print-quality", QUALITY[o.quality]), media_col(o)])


async def rasterize(pdf: str, out: str, o: Options) -> None:
    W, H = o.paper_pt
    duplex = [] if o.duplex == "one" else ["-dDuplex", f"-dTumble={'true' if o.duplex == 'short' else 'false'}"]
    await mfp._gs(["-sDEVICE=pwgraster", f"-r{600 if o.quality == 'high' else 300}",
                   f"-dDEVICEWIDTHPOINTS={W:.2f}", f"-dDEVICEHEIGHTPOINTS={H:.2f}", "-dFIXEDMEDIA", "-dPDFFitPage",
                   f"-dcupsColorSpace={19 if o.color == 'color' else 18}", "-dcupsBitsPerColor=8", *duplex,
                   f"-sOutputFile={out}", pdf])
