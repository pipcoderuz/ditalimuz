"""Kurs yaratish/tahrirlash formasining admin sozlaydigan maydonlari.

Asosiy maydonlar (builtin) qiymati Course ustunlarida, admin qo'shganlari Course.extra_data[kalit] da saqlanadi.
Ma'lumot yo'qolmasligi uchun:
  * olib tashlangan maydon faqat yashiriladi (is_active=False), kurslardagi qiymat joyida qoladi va qaytarilganda yana chiqadi;
  * turi o'zgargan maydonning eski qiymati foydalanuvchi uni o'zi o'zgartirmaguncha qayta yozilmaydi (courses/course_form.py).
"""
import datetime
import re

from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Max
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.text import slugify

from accounts.richtext import LOOKS_LIKE_HTML, html_to_plain, render_rich

from .models import FormDefinition, FormFieldDef
from .texts import RU, language, tr, word

T = FormFieldDef.Type
CHOICE_TYPES = (T.SELECT, T.MULTISELECT)
FILE_TYPES = (T.IMAGE, T.FILE)

BUILTINS = [
    {"key": "title", "label": "Nomi", "field_type": T.TEXT, "required": True},
    {"key": "description", "label": "Tavsif", "field_type": T.RICHTEXT, "required": True},
    {"key": "start_date", "label": "Boshlanish sanasi (ixtiyoriy)", "field_type": T.DATE, "half_width": True},
    {"key": "end_date", "label": "Tugash sanasi (ixtiyoriy)", "field_type": T.DATE, "half_width": True},
    {"key": "is_published", "label": "Talabalarga ko'rinsin", "field_type": T.CHECKBOX},
    {"key": "invite_only", "label": "Faqat taklif bilan", "field_type": T.CHECKBOX,
     "help_text": "Kurs katalogda ko'rinmaydi. Talaba taklif havolasi yoki siz yuklagan ro'yxat orqali qo'shiladi."},
]
# Kurslar katalogidagi filtrlar. Oddiy maydonlar: administrator variantlarini o'zgartiradi, olib tashlaydi yoki boshqasini qo'shadi
CATALOG_FIELDS = [
    {"key": "yonalish", "label": "Yo'nalish", "field_type": T.SELECT, "in_catalog": True, "half_width": True,
     "choices_text": "Dasturlash asoslari\nVeb dasturlash\nMobil ilovalar\nMa'lumotlar tahlili\nSun'iy intellekt\nBoshqa"},
    {"key": "daraja", "label": "Daraja", "field_type": T.SELECT, "in_catalog": True, "half_width": True, "choices_text": "Boshlang'ich\nO'rta\nYuqori"},
]
# Asosiy maydon qaysi turlarga o'tkazilishi mumkin (Course ustuni sig'diradigan turlar)
BUILTIN_TYPES = {"description": (T.RICHTEXT, T.TEXTAREA, T.TEXT)}
LOCKED = ("title",)                              # bularsiz kurs bo'lmaydi: olib tashlanmaydi, doim majburiy
NEVER_REQUIRED = ("title", "is_published", "invite_only")       # «Majburiy» belgisi ma'nosiz bo'lganlar


def get_definition():
    """Kurs formasi (yagona). Birinchi murojaatda asosiy maydonlar bilan yaratiladi."""
    form = FormDefinition.objects.filter(purpose=FormDefinition.Purpose.COURSE).order_by("pk").first()
    if form is None:
        with transaction.atomic():
            form, created = FormDefinition.objects.get_or_create(
                slug="_kurs-formasi", defaults={"title": "Kurs yaratish formasi", "purpose": FormDefinition.Purpose.COURSE})
            if created:
                FormFieldDef.objects.bulk_create(
                    [FormFieldDef(form=form, builtin=True, order=n, **row) for n, row in enumerate(BUILTINS, start=1)]
                    + [FormFieldDef(form=form, order=n, **row) for n, row in enumerate(CATALOG_FIELDS, start=len(BUILTINS) + 1)])
    return form


def active_fields():
    return list(get_definition().fields.filter(is_active=True))


def catalog_fields():
    """Katalogda filtr bo'ladigan maydonlar."""
    return [fd for fd in active_fields() if fd.in_catalog and fd.field_type in CHOICE_TYPES]


def allowed_types(fd):
    return BUILTIN_TYPES.get(fd.key, (fd.field_type,)) if fd.builtin else tuple(T)


def new_key(form, label):
    """Lotin harfli takrorlanmas kalit. Olib tashlangan maydonlar ham hisobga olinadi: ularning ma'lumoti aralashib ketmasin."""
    base = slugify(label)[:34].strip("-_") or "maydon"
    taken = set(form.fields.values_list("key", flat=True)) | set(usage())
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    return key


def next_order(form):
    return (form.fields.aggregate(m=Max("order"))["m"] or 0) + 1


def usage():
    """{kalit: nechta kursda to'ldirilgan}"""
    from courses.models import Course

    counts = {}
    for data in Course.objects.values_list("extra_data", flat=True):
        for key in data or {}:
            counts[key] = counts.get(key, 0) + 1
    return counts


# ------------------------------------------------------------------ Saqlangan qiymatlar
def is_file(value):
    return isinstance(value, dict) and "file" in value


def file_url(value):
    return default_storage.url(value["file"])


def parse_date(value):
    try:
        return datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def as_text(value):
    """Saqlangan istalgan qiymatning oddiy matn ko'rinishi."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return tr("Ha") if value else tr("Yo'q")
    if is_file(value):
        return value.get("name", "")
    if isinstance(value, list):
        return ", ".join(map(str, value))
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return html_to_plain(str(value))


def to_initial(value, field_type):
    """Saqlangan qiymatni maydonning HOZIRGI turiga moslaydi. Mos kelmasa None: forma bo'sh ko'rinadi, eski qiymat saqlanib qoladi."""
    if value is None:
        return None
    if field_type in FILE_TYPES:
        return value if is_file(value) else None
    if is_file(value):
        return None
    if field_type == T.CHECKBOX:
        return value if isinstance(value, bool) else None
    if isinstance(value, bool):
        return None
    if field_type in CHOICE_TYPES:          # variant bir qatorli bo'ladi: ko'p qatorli qiymatni brauzer o'zgartirib yuboradi
        if isinstance(value, list) and field_type == T.MULTISELECT:
            return value
        return [" ".join(as_text(value).split())] if field_type == T.MULTISELECT else " ".join(as_text(value).split())
    if field_type == T.RICHTEXT:
        return value if isinstance(value, str) else as_text(value)
    if field_type == T.DATE:
        return parse_date(value)
    if field_type == T.NUMBER:
        try:
            return int(value) if float(value).is_integer() else float(value)
        except (TypeError, ValueError, OverflowError):
            return None
    return as_text(value)


def display_items(course):
    """Kurs sahifasida ko'rinadigan qo'shimcha maydonlar: [{label, kind, value}] (maydonlar tartibida)."""
    data, russian = course.extra_data or {}, (course.extra_data_ru or {}) if language() == RU else {}
    items = []
    for fd in active_fields():
        value = russian.get(fd.key) or data.get(fd.key)
        if fd.builtin or not fd.show_on_page or value in (None, "", [], False):
            continue
        item = {"label": word(fd.label), "kind": "text", "value": as_text(value)}
        if is_file(value):
            item.update(kind="image" if fd.field_type == T.IMAGE else "file", value={"url": file_url(value), "name": value.get("name", "")})
        elif value is True:
            item["kind"] = "check"
        elif isinstance(value, list):
            item.update(kind="list", value=[tr(v) for v in value])
        elif fd.field_type == T.SELECT:
            item["value"] = tr(item["value"])
        elif fd.field_type == T.RICHTEXT and LOOKS_LIKE_HTML.search(str(value)):
            item.update(kind="rich", value=render_rich(value))
        elif fd.field_type == T.URL and re.match(r"https?://", str(value), re.I):
            item["kind"] = "url"
        elif fd.field_type == T.DATE and parse_date(value):
            item["value"] = f"{parse_date(value):%d.%m.%Y}"
        if item["kind"] == "text":
            item["value"] = mark_safe(escape(item["value"]).replace("\n", "<br>"))
        items.append(item)
    return items
