"""Make the agent's answers look right in Telegram.

Telegram shows no markdown tables, and raw markdown leaves ** # | marks on the phone. So:
- text becomes Telegram's own formatting (HTML mode): bold, italics, code, links, • bullets, headings in bold
- every table becomes a picture of a real table (header row, lines, numbers right-aligned, long text wrapped)"""
from __future__ import annotations

import html
import io
import re

from .textfmt import _BOLD, _BULLET, _CODE, _HEAD, _ITAL, _LINK, _RULE, _TROW, _TSEP

FENCE = re.compile(r"```[^\n]*\n(.*?)(?:```|\Z)", re.S)
NUMBER = re.compile(r"^[(\-+]?\s*(?:₹|Rs\.?|INR|\$|USD|€)?\s*[-+]?[\d,]+(?:\.\d+)?\s*(?:%|/-|[kKmMlL]|cr|Cr|MT|kg|t)?\)?$")
PALETTE = {"head": (15, 118, 110), "head_ink": (255, 255, 255), "ink": (30, 41, 59), "zebra": (241, 245, 249),
           "rule": (203, 213, 225), "paper": (255, 255, 255)}
ROWS_PER_PICTURE = 25
MAX_PICTURES = 4


# ------------------------------------------------------------------ splitting
def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", s)]


def split_tables(md: str) -> list[tuple[str, object]]:
    """[("text", markdown) | ("table", rows)] in the order they appear. Tables inside ``` blocks are left as text."""
    lines = (md or "").replace("\r\n", "\n").split("\n")
    out: list[tuple[str, object]] = []
    buf: list[str] = []
    fenced = False
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):
            fenced = not fenced
        if not fenced and _TROW.match(ln) and i + 1 < len(lines) and _TSEP.match(lines[i + 1]):
            rows = [_cells(ln)]
            i += 2
            while i < len(lines) and _TROW.match(lines[i]):
                rows.append(_cells(lines[i]))
                i += 1
            if buf:
                out.append(("text", "\n".join(buf)))
                buf = []
            out.append(("table", rows))
            continue
        buf.append(ln)
        i += 1
    if buf:
        out.append(("text", "\n".join(buf)))
    return [(k, v) for k, v in out if k == "table" or str(v).strip()]


# ------------------------------------------------------------------ text
def plain(s: str) -> str:
    """Markdown markers removed (for table cells and the no-formatting fallback)."""
    s = re.sub(r"<br\s*/?>", "\n", s or "", flags=re.I)
    s = _CODE.sub(lambda m: m.group(1), s)
    s = _LINK.sub(lambda m: m.group(1), s)
    s = _BOLD.sub(lambda m: m.group(2), s)
    s = _ITAL.sub(lambda m: m.group(1), s)
    return s


def _inline(s: str) -> str:
    codes: list[str] = []

    def keep(m):
        codes.append(m.group(1))
        return f"\x00{len(codes) - 1}\x00"

    s = _CODE.sub(keep, s)
    s = html.escape(s, quote=False)
    s = _LINK.sub(lambda m: f'<a href="{html.escape(html.unescape(m.group(2)))}">{m.group(1)}</a>', s)
    s = _BOLD.sub(lambda m: f"<b>{m.group(2)}</b>", s)
    s = _ITAL.sub(lambda m: f"<i>{m.group(1)}</i>", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: f"<code>{html.escape(codes[int(m.group(1))], quote=False)}</code>", s)


def to_html(md: str) -> str:
    """Markdown -> Telegram HTML (parse_mode=HTML)."""
    blocks: list[str] = []

    def fence(m):
        blocks.append(m.group(1).rstrip("\n"))
        return f"\x01{len(blocks) - 1}\x01"

    md = FENCE.sub(fence, (md or "").replace("\r\n", "\n"))
    out = []
    for ln in md.split("\n"):
        if re.fullmatch(r"\x01\d+\x01", ln.strip()):
            out.append(ln.strip())
        elif _RULE.match(ln):
            out.append("")
        elif _HEAD.match(ln):
            out.append(f"<b>{_inline(_HEAD.match(ln).group(2))}</b>")
        elif _BULLET.match(ln):
            ind, _, body = _BULLET.match(ln).groups()
            out.append("   " * (len(ind) // 2) + "• " + _inline(body))
        else:
            out.append(_inline(ln))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return re.sub(r"\x01(\d+)\x01", lambda m: f"<pre>{html.escape(blocks[int(m.group(1))], quote=False)}</pre>", text)


def table_text(rows: list[list[str]]) -> str:
    """A table as aligned monospace text (used only if a picture cannot be drawn)."""
    cells = [[plain(c).replace("\n", " ") for c in r] for r in rows]
    n = max(len(r) for r in cells)
    cells = [r + [""] * (n - len(r)) for r in cells]
    w = [max(len(r[i]) for r in cells) for i in range(n)]
    lines = [" │ ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip() for r in cells]
    lines.insert(1, "─┼─".join("─" * x for x in w))
    return "```\n" + "\n".join(lines) + "\n```"


# ------------------------------------------------------------------ table pictures
def _fonts(size: int):
    from PIL import ImageFont

    for reg, bold in (("segoeui.ttf", "segoeuib.ttf"), ("arial.ttf", "arialbd.ttf"), ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")):
        try:
            return ImageFont.truetype(reg, size), ImageFont.truetype(bold, size)
        except OSError:
            continue
    f = ImageFont.load_default(size=size)
    return f, f


def _wrap(text: str, font, width: float) -> list[str]:
    out = []
    for para in (text or "").split("\n"):
        line = ""
        for word in para.split(" "):
            cand = f"{line} {word}" if line else word
            if font.getlength(cand) <= width:
                line = cand
                continue
            if line:
                out.append(line)
            while font.getlength(word) > width and len(word) > 1:      # one very long word: break it
                k = len(word)
                while k > 1 and font.getlength(word[:k]) > width:
                    k -= 1
                out.append(word[:k])
                word = word[k:]
            line = word
        out.append(line)
    return out or [""]


def table_png(rows: list[list[str]], size: int = 26, max_width: int = 1080) -> list[bytes]:
    """Pictures of the table (the header is repeated on each picture when it is long)."""
    from PIL import Image, ImageDraw

    reg, bold = _fonts(size)
    cells = [[plain(c).strip() for c in r] for r in rows]
    n = max(len(r) for r in cells)
    cells = [r + [""] * (n - len(r)) for r in cells]
    head, body = cells[0], cells[1:] or [[""] * n]
    px, py, lh = 14, 9, round(size * 1.35)
    natural = [max([bold.getlength(x) for x in head[i].split("\n")] +
                   [reg.getlength(x) for r in body for x in r[i].split("\n")]) + 2 * px for i in range(n)]
    numeric = [all(NUMBER.match(r[i]) for r in body if r[i]) and any(r[i] for r in body) for i in range(n)]
    if sum(natural) > max_width:     # too wide for a phone: wrap text columns, but never split a number or a word
        def longest_word(i):
            words = [w for r in cells for w in r[i].split()]
            return max([(bold if r is head else reg).getlength(w) for r in [head] for w in r[i].split()] +
                       [reg.getlength(w) for w in words] + [0]) + 2 * px
        least = [natural[i] if numeric[i] or natural[i] <= 190 else min(natural[i], max(min(longest_word(i), 320), 110)) for i in range(n)]
        room, give = max_width - sum(least), sum(natural) - sum(least)
        natural = [lo + (nat - lo) * room / give if room > 0 and give else lo for lo, nat in zip(least, natural)]
    widths = [int(w) + 1 for w in natural]

    def layout(r, font):
        wrapped = [_wrap(c, font, widths[i] - 2 * px) for i, c in enumerate(r)]
        return wrapped, max(len(w) for w in wrapped) * lh + 2 * py

    pictures = []
    for start in range(0, len(body), ROWS_PER_PICTURE):
        chunk = [(head, bold, True)] + [(r, reg, False) for r in body[start:start + ROWS_PER_PICTURE]]
        laid = [(layout(r, f), f, h) for r, f, h in chunk]
        W, H = sum(widths) + 1, sum(h for (_, h), _, _ in laid) + 1
        im = Image.new("RGB", (W, H), PALETTE["paper"])
        d = ImageDraw.Draw(im)
        y = 0
        for k, ((wrapped, h), font, is_head) in enumerate(laid):
            if is_head:
                d.rectangle([0, y, W - 1, y + h], fill=PALETTE["head"])
            elif k % 2 == 0:
                d.rectangle([0, y, W - 1, y + h], fill=PALETTE["zebra"])
            x = 0
            for i, lines in enumerate(wrapped):
                for j, t in enumerate(lines):
                    tx = x + widths[i] - px - font.getlength(t) if numeric[i] and not is_head else x + px
                    d.text((tx, y + py + j * lh), t, font=font, fill=PALETTE["head_ink"] if is_head else PALETTE["ink"])
                x += widths[i]
            y += h
            d.line([0, y, W, y], fill=PALETTE["rule"])
        x = 0
        for w in widths[:-1]:
            x += w
            d.line([x, 0, x, H], fill=PALETTE["rule"])
        d.rectangle([0, 0, W - 1, H - 1], outline=PALETTE["rule"])
        b = io.BytesIO()
        im.save(b, "PNG", optimize=True)
        pictures.append(b.getvalue())
        if len(pictures) >= MAX_PICTURES:
            break
    return pictures
