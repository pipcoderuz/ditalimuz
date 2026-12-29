"""Kurs havolasi Telegram va boshqa messenjerlarda chiqadigan rasm (1200×630): nomi, yo'nalishi, o'qituvchisi, sayt rangida.

Shrift — Inter (courses/fonts/, OFL litsenziyasi), lotin va kirill harflari bilan qisqartirilgan nusxa.
"""
import io
import re
from pathlib import Path

from django.core.files.storage import default_storage
from PIL import Image, ImageDraw, ImageFont, ImageOps

SIZE = WIDTH, HEIGHT = 1200, 630
PAD, COVER = 72, 440
FONTS = Path(__file__).resolve().parent / "fonts"
MISSING = re.compile(r"[^\u0020-\u007e\u00a0-\u024f\u02b0-\u02ff\u0400-\u052f\u2010-\u2044\u20ac\u2116\u2122]")     # shriftda yo'q belgilar (emoji)


def _font(size, bold=True):
    return ImageFont.truetype(FONTS / ("Inter_700Bold.ttf" if bold else "Inter_500Medium.ttf"), size)


def _clean(text):
    return " ".join(MISSING.sub(" ", text or "").split())


def _cut(text, font, width):
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _wrap(text, font, width):
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and font.getlength(longer) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


def _fit_title(text, width, height):
    """Sarlavha sig'adigan eng katta o'lcham; eng kichigida ham sig'masa, oxiri «…» bilan kesiladi."""
    for size in (76, 66, 56, 48):
        font, step = _font(size), round(size * 1.18)
        lines, room = _wrap(text, font, width), height // step
        if len(lines) <= room and all(font.getlength(line) <= width for line in lines):
            break
    if len(lines) > room:
        lines = [*lines[:room - 1], " ".join(lines[room - 1:])]
    return font, step, [_cut(line, font, width) for line in lines]


def _background(palette):
    start, end = (tuple(map(int, palette[shade].split())) for shade in (900, 600))
    mask = Image.linear_gradient("L").rotate(90).resize(SIZE)
    return Image.composite(Image.new("RGB", SIZE, end), Image.new("RGB", SIZE, start), mask)


def _cover(name):
    try:
        with default_storage.open(name) as f, Image.open(f) as img:
            return ImageOps.fit(ImageOps.exif_transpose(img).convert("RGB"), (COVER, HEIGHT))
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def draw(*, title, site_name, palette, tags=(), teacher="", cover=""):
    """JPEG baytlari."""
    img = _background(palette)
    picture = _cover(cover) if cover else None
    if picture:
        img.paste(picture, (WIDTH - COVER, 0))
    width = WIDTH - 2 * PAD - (COVER if picture else 0)
    pen, white = ImageDraw.Draw(img), (255, 255, 255)

    font = _font(34)
    pen.text((PAD, PAD), _cut(_clean(site_name), font, width), font=font, fill=white, anchor="lt")
    x, y, font = PAD, PAD + 78, _font(28, bold=False)
    for tag in filter(None, map(_clean, tags)):
        w = font.getlength(tag)
        if x + w + 40 > PAD + width:
            break
        pen.rounded_rectangle((x, y, x + w + 40, y + 50), 25, outline=white, width=2)
        pen.text((x + 20, y + 25), tag, font=font, fill=white, anchor="lm")
        x += w + 56
    top, bottom = y + (84 if x > PAD else 0), HEIGHT - PAD - (64 if teacher else 0)
    font, step, lines = _fit_title(_clean(title) or _clean(site_name), width, bottom - top)
    y = top + (bottom - top - step * len(lines)) // 2
    for line in lines:
        pen.text((PAD, y), line, font=font, fill=white)
        y += step
    if teacher:
        font = _font(32, bold=False)
        pen.text((PAD, HEIGHT - PAD), _cut(_clean(teacher), font, width), font=font, fill=white, anchor="lb")

    out = io.BytesIO()
    img.save(out, "JPEG", quality=88, optimize=True)
    return out.getvalue()
