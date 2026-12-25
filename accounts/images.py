"""Yuklangan rasmlarni tekshirish va saqlashga tayyorlash (burish, kichraytirish, qayta siqish)."""
import io

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

from design.texts import get_text

MAX_IMAGE_MB = 15
MAX_PIXELS = 60_000_000
# MPO — ko'p telefonlar (Samsung, iPhone) saqlaydigan JPEG turi: fayl .jpg bo'lsa ham Pillow uni "MPO" deb taniydi
OUTPUT = {"JPEG": ("JPEG", ".jpg"), "MPO": ("JPEG", ".jpg"), "PNG": ("PNG", ".png"), "WEBP": ("WEBP", ".webp"), "GIF": ("GIF", ".gif"),
          "BMP": ("PNG", ".png")}


def prepare_image(f, max_side=2000):
    """(ContentFile, kengaytma) qaytaradi. Yaroqsiz fayl uchun tushunarli matnli ValidationError beradi.

    Rasm EXIF bo'yicha to'g'ri burchakka buriladi, katta bo'lsa kichraytiriladi; GPS kabi metama'lumotlar saqlanmaydi.
    """
    if f.size > MAX_IMAGE_MB * 1024 * 1024:
        raise ValidationError(get_text("account_msg.rasm_hajmi_mb_dan_oshmasligi", chegara=MAX_IMAGE_MB))
    try:
        f.seek(0)
        img = Image.open(f)
        if img.format not in OUTPUT:
            raise ValidationError(get_text("account_msg.faqat_jpg_png_gif_yoki"))
        if img.width * img.height > MAX_PIXELS:
            raise ValidationError(get_text("account_msg.rasm_olchami_juda_katta_kichikroq"))
        fmt, ext = OUTPUT[img.format]
        if img.format != "MPO" and getattr(img, "is_animated", False):   # animatsiya buzilmasin
            img.verify()
            f.seek(0)
            return ContentFile(f.read()), ext
        icc = img.info.get("icc_profile")
        img = ImageOps.exif_transpose(img)
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        options = {"JPEG": {"quality": 88, "progressive": True}, "WEBP": {"quality": 88}}.get(fmt, {})
        if icc:
            options["icc_profile"] = icc
        if fmt == "JPEG" and img.mode not in ("RGB", "L", "CMYK"):
            img = img.convert("RGB")
        img.info.pop("exif", None)
        out = io.BytesIO()
        img.save(out, fmt, **options)
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValidationError(get_text("account_msg.bu_rasm_fayli_emas_yoki"))
    return ContentFile(out.getvalue()), ext
