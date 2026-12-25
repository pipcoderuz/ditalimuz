"""Saytdagi doimiy yozuvlar (tugma, sarlavha, rol nomi, xabar). Admin ularni «Yozuvlar» sahifasida o'zgartiradi.

Shablonda: {% load design_tags %}{% txt "login.title" %}, qiymat bilan: {% txt "quiz.passed" ball=quiz.pass_score %}.
Python'da: get_text("notice.kursiga_yozildi", ism=..., kurs=...).
Yangi yozuv qo'shish uchun uni design/text_catalog.py ro'yxatiga kiritish kifoya — u admin sahifasida o'zi paydo bo'ladi.
Bazada faqat o'zgartirilgan yozuvlar saqlanadi.
"""
import re
from contextvars import ContextVar

from .text_catalog import TEXT_GROUPS

DEFAULTS = {key: default for _, rows in TEXT_GROUPS for key, _, default in rows}
PLACEHOLDER = re.compile(r"\{(\w+)\}")
# Model va formalardagi nomlar (rol, test turi, maydon nomi) kalit bilan emas, asl matni bilan topiladi
WORD_KEYS = {}
for _key, _default in DEFAULTS.items():
    if _key.split(".")[0] in ("role", "kind", "field"):
        WORD_KEYS.setdefault(_default, _key)

_saved = ContextVar("site_texts", default=None)


def site_text_middleware(get_response):
    """So'rov davomida o'zgartirilgan yozuvlar bazadan bir marta o'qiladi. So'rovdan tashqarida (WebSocket) har safar o'qiladi."""
    def middleware(request):
        token = _saved.set({})
        try:
            return get_response(request)
        finally:
            _saved.reset(token)
    return middleware


def _overrides():
    from .models import SiteText

    cache = _saved.get()
    if cache is None:
        return dict(SiteText.objects.values_list("key", "value"))
    if "texts" not in cache:
        cache["texts"] = dict(SiteText.objects.values_list("key", "value"))
    return cache["texts"]


def fill(text, values):
    """{nom} o'rniga qiymat qo'yadi. Noma'lum belgi o'zgarishsiz qoladi: admin xato yozsa ham sahifa ishlayveradi."""
    return PLACEHOLDER.sub(lambda m: str(values[m[1]]) if m[1] in values else m[0], text) if values else text


def default_text(key, /, **values):
    return fill(DEFAULTS[key], values)


def get_text(key, /, **values):
    """Admin yozgan matn, bo'lmasa standart matn."""
    default = DEFAULTS[key]          # noma'lum kalit — dasturchi xatosi, darhol ko'rinsin
    return fill(_overrides().get(key) or default, values)


def word(text):
    """Kodda yozilgan nomning (rol, tur, forma maydoni) admin o'zgartirgan ko'rinishi; ro'yxatda bo'lmasa — o'zi."""
    key = WORD_KEYS.get(str(text))
    return get_text(key) if key else text


def word_choices(choices):
    return [(value, word(label)) for value, label in choices]


def display(field):
    """Modelda: get_role_display = display("role") — tanlov nomini admin o'zgartirgan ko'rinishda qaytaradi."""
    def method(self):
        value = getattr(self, field)
        return word(dict(self._meta.get_field(field).flatchoices).get(value, value))
    return method
