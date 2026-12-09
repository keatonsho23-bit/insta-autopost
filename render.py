"""Make Instagram post images (1080x1350, 4:5).

- text_card(title, label): text-only card for days without a photo
- photo_card(photo, title, label): crops the user's photo to 4:5 and lays the
  title over a dark gradient at the bottom
Both carry the same footer (classroom name + handle) so the feed looks unified.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

W, H = 1080, 1350

# Brand (change here to restyle every post)
NAVY = (27, 43, 77)
CREAM = (250, 246, 238)
YELLOW = (255, 199, 44)
WHITE = (255, 255, 255)
CLASSROOM = "井上先生｜スマホ・パソコン教室"
HANDLE = "@inoue_sho_pc"

FONT_DIRS = [
    "/usr/share/fonts/opentype/noto",
    "/usr/share/fonts/opentype/noto-cjk",
    "/usr/share/fonts/truetype/noto",
]

# Characters that must not start a line (basic Japanese kinsoku)
NO_START = set("、。，．・：；？！ー）」』】〉》〕ゃゅょっぁぃぅぇぉャュョッァィゥェォ…")


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    # Ubuntu's fonts-noto-cjk ships only Regular/Bold; Black/Medium come with
    # fonts-noto-cjk-extra. Fall back to the nearest weight that exists.
    names = {"black": ["Black", "Bold"], "bold": ["Bold", "Black"],
             "medium": ["Medium", "Regular", "Bold"]}[weight]
    for n in names:
        for d in FONT_DIRS:
            p = Path(d) / f"NotoSansCJK-{n}.ttc"
            if p.exists():
                return ImageFont.truetype(str(p), size, index=0)  # index 0 = JP
    raise FileNotFoundError("Japanese font Noto Sans CJK not found (install fonts-noto-cjk)")


# Break after these (particles / punctuation) so lines end at natural phrase boundaries
BREAK_AFTER = set("、。，！？!?」』）)がはをにでの")


def phrases(text: str) -> list[str]:
    out, cur = [], ""
    for i, ch in enumerate(text):
        cur += ch
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if ch in BREAK_AFTER and nxt and nxt not in NO_START and nxt not in BREAK_AFTER:
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def wrap(text: str, f: ImageFont.FreeTypeFont, max_w: int, stats: dict | None = None) -> list[str]:
    """Wrap Japanese text by width at phrase boundaries; explicit newlines are kept."""
    lines: list[str] = []
    cuts = 0
    for para in text.split("\n"):
        line = ""
        for ph in phrases(para):
            if f.getlength(line + ph) <= max_w or not line:
                line += ph
            else:
                lines.append(line)
                line = ph
            while f.getlength(line) > max_w and len(line) > 1:  # phrase longer than a line
                cut = len(line)
                while cut > 1 and f.getlength(line[:cut]) > max_w:
                    cut -= 1
                while cut > 1 and line[cut] in NO_START:
                    cut -= 1
                lines.append(line[:cut])
                line = line[cut:]
                cuts += 1
        lines.append(line)
    if stats is not None:
        stats["cuts"] = cuts
    return lines


def fit_title(text: str, weight: str, max_w: int, max_lines: int, sizes=range(120, 55, -6)):
    """Largest size that fits; prefer sizes where the author's own line breaks are kept."""
    want = text.count("\n") + 1
    fallback = None
    for s in sizes:
        f = font(weight, s)
        st: dict = {}
        lines = wrap(text, f, max_w, st)
        if len(lines) <= max_lines:
            if st["cuts"] == 0 and ("\n" not in text or len(lines) == want):
                return f, lines
            fallback = fallback or (f, lines)
    return fallback or (f, lines[:max_lines])


def draw_lines(d: ImageDraw.ImageDraw, lines, f, x, y, fill, line_gap=1.3, anchor="la", shadow=None):
    step = int(f.size * line_gap)
    for i, ln in enumerate(lines):
        pos = (x, y + i * step)
        if shadow:
            d.text((pos[0] + 3, pos[1] + 4), ln, font=f, fill=shadow, anchor=anchor)
        d.text(pos, ln, font=f, fill=fill, anchor=anchor)
    return y + len(lines) * step


def chip(d: ImageDraw.ImageDraw, x, y, text, bg, fg, size=38):
    f = font("bold", size)
    w = int(f.getlength(text))
    pad_x, pad_y = 28, 14
    d.rounded_rectangle((x, y, x + w + pad_x * 2, y + size + pad_y * 2), radius=(size + pad_y * 2) // 2, fill=bg)
    d.text((x + pad_x, y + pad_y + size // 2 + 2), text, font=f, fill=fg, anchor="lm")


def footer(d: ImageDraw.ImageDraw, color, sub):
    d.line((80, H - 150, W - 80, H - 150), fill=sub, width=2)
    d.text((80, H - 95), CLASSROOM, font=font("bold", 34), fill=color, anchor="lm")
    d.text((W - 80, H - 95), HANDLE, font=font("medium", 30), fill=sub, anchor="rm")


def text_card(title: str, label: str = "スマホの小ワザ") -> Image.Image:
    im = Image.new("RGB", (W, H), CREAM)
    d = ImageDraw.Draw(im)
    # corner accent
    d.ellipse((W - 330, -230, W + 230, 330), fill=YELLOW)
    d.rectangle((0, 0, 24, H), fill=NAVY)
    chip(d, 80, 140, label, NAVY, WHITE)
    f, lines = fit_title(title, "black", W - 160, 5)
    block_h = len(lines) * int(f.size * 1.3)
    y0 = max(300, (H - block_h) // 2 - 40)
    end = draw_lines(d, lines, f, 80, y0, NAVY)
    d.rectangle((80, end + 30, 240, end + 44), fill=YELLOW)
    footer(d, NAVY, (120, 128, 150))
    return im


def load(photo: Path | Image.Image) -> Image.Image:
    src = photo if isinstance(photo, Image.Image) else Image.open(photo)
    return ImageOps.exif_transpose(src).convert("RGB")


def soften_top(im: Image.Image, until: float = 0.30) -> Image.Image:
    """Blur and slightly darken the top of the picture (busy backgrounds, people
    behind the subject), fading back to sharp by `until` (fraction of height)."""
    w, h = im.size
    blur = Image.blend(im.filter(ImageFilter.GaussianBlur(max(w, h) / 90)),
                       Image.new("RGB", im.size, (20, 24, 36)), 0.25)
    mask = Image.new("L", (1, h))
    a, b = h * until * 0.55, h * until
    for y in range(h):
        mask.putpixel((0, y), 255 if y < a else max(0, int(255 * (1 - (y - a) / (b - a)))))
    return Image.composite(blur, im, mask.resize(im.size))


def photo_plain(photo: Path | Image.Image, focus_y: float = 0.45) -> Image.Image:
    """Extra carousel pages: just cropped to 4:5, no text."""
    return ImageOps.fit(load(photo), (W, H), Image.LANCZOS, centering=(0.5, focus_y))


def photo_card(photo: Path | Image.Image, title: str, label: str = "スマホの小ワザ",
               blur_top: bool = False, focus_y: float = 0.45) -> Image.Image:
    src = load(photo)
    if blur_top:
        src = soften_top(src)
    im = ImageOps.fit(src, (W, H), Image.LANCZOS, centering=(0.5, focus_y))
    # dark gradient over the lower half so white text stays readable
    grad = Image.new("L", (1, H))
    for yy in range(H):
        t = max(0.0, (yy - H * 0.38) / (H * 0.62))
        grad.putpixel((0, yy), int(235 * min(1.0, t) ** 1.2))
    shade = Image.new("RGB", (W, H), (10, 16, 32))
    im = Image.composite(shade, im, grad.resize((W, H)))
    d = ImageDraw.Draw(im)
    f, lines = fit_title(title, "black", W - 160, 3, sizes=range(96, 50, -6))
    step = int(f.size * 1.3)
    y0 = H - 210 - len(lines) * step
    chip(d, 80, y0 - 90, label, YELLOW, NAVY)
    draw_lines(d, lines, f, 80, y0, WHITE, shadow=(0, 0, 0))
    footer(d, WHITE, (200, 205, 220))
    return im


# ---------------------------------------------------------------- reels

RW, RH = 1080, 1920


def reel_overlay(title: str, label: str = "スマホの小ワザ") -> Image.Image:
    """Transparent 1080x1920 layer for Reels: dark gradient + label + title +
    classroom line. Kept above the bottom ~380px that Instagram's UI covers."""
    ov = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    grad = Image.new("L", (1, RH))
    for y in range(RH):
        t = max(0.0, (y - RH * 0.55) / (RH * 0.45))
        grad.putpixel((0, y), int(200 * min(1.0, t) ** 1.1))
    shade = Image.new("RGBA", (RW, RH), (10, 16, 32, 255))
    shade.putalpha(grad.resize((RW, RH)))
    ov = Image.alpha_composite(ov, shade)
    d = ImageDraw.Draw(ov)
    f, lines = fit_title(title, "black", RW - 160, 3, sizes=range(92, 50, -4))
    step = int(f.size * 1.3)
    y0 = 1500 - len(lines) * step
    chip(d, 80, y0 - 95, label, YELLOW, NAVY)
    end = draw_lines(d, lines, f, 80, y0, WHITE, shadow=(0, 0, 0))
    d.text((80, end + 40), f"{CLASSROOM}  {HANDLE}", font=font("bold", 32), fill=(225, 228, 238), anchor="lm")
    return ov


def top_blur_mask(until: float = 0.30) -> Image.Image:
    m = Image.new("L", (1, RH))
    a, b = RH * until * 0.67, RH * until
    for y in range(RH):
        m.putpixel((0, y), 255 if y < a else max(0, int(255 * (1 - (y - a) / (b - a)))))
    return m.resize((RW, RH))
