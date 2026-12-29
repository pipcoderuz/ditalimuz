"""Saytdagi doimiy yozuvlar (tugma, sarlavha, rol nomi, xabar) va ularning tili. Admin ularni «Yozuvlar» sahifasida o'zgartiradi.

Shablonda: {% load design_tags %}{% txt "login.title" %}, qiymat bilan: {% txt "quiz.passed" ball=quiz.pass_score %}.
Python'da: get_text("notice.kursiga_yozildi", ism=..., kurs=...).
Yangi yozuv qo'shish uchun uni design/text_catalog.py ro'yxatiga va ruschasini design/text_ru.py ga kiritish kifoya —
u admin sahifasida o'zi paydo bo'ladi. Bazada faqat o'zgartirilgan yozuvlar saqlanadi.

Admin o'zgartirmaydigan matn (boshqaruv sahifalari, muharrir): {% tr "Saqlash" %}, tr("{ism} qo'shildi.", ism=...).
Ruschasi design/phrases_ru.py da. Admin bazada yozgan matn (menyu, bloklar, formalar): {{ item.label|word }}.
Kodda hamma matn eski o'zbek yozuvida (o', sh) turadi, yangi alifboga design/alphabet.py o'tkazadi.
"""
import hashlib
import re
from contextvars import ContextVar

from django.utils.functional import lazy
from django.utils.safestring import mark_safe
from django.utils.translation import get_language, override

from .alphabet import to_new, to_new_html
from .phrases_ru import RU_PHRASES, UZ_FALLBACKS
from .text_catalog import TEXT_GROUPS
from .text_ru import RU_TEXTS

DEFAULTS = {key: default for _, rows in TEXT_GROUPS for key, _, default in rows}
PLACEHOLDER = re.compile(r"\{(\w+)\}")
CYRILLIC = re.compile(r"[а-яё]", re.I)
UZ, RU = "uz", "ru"
# Model va formalardagi nomlar (rol, test turi, maydon nomi) kalit bilan emas, asl matni bilan topiladi
WORD_KEYS = {}
RU_BY_SOURCE = {}
for _key, _default in DEFAULTS.items():
    if _key.split(".")[0] in ("role", "kind", "field"):
        WORD_KEYS.setdefault(_default, _key)
    RU_BY_SOURCE.setdefault(_default, RU_TEXTS[_key])
RU_BY_SOURCE.update(RU_PHRASES)

_saved = ContextVar("site_texts", default=None)


def language():
    return RU if (get_language() or UZ).startswith(RU) else UZ


def site_text_middleware(get_response):
    """So'rov davomida o'zgartirilgan yozuvlar bazadan bir marta o'qiladi. So'rovdan tashqarida (WebSocket) har safar o'qiladi."""
    def middleware(request):
        token = _saved.set({})
        try:
            return get_response(request)
        finally:
            _saved.reset(token)
    return middleware


def _cached(name, load):
    cache = _saved.get()
    if cache is None:
        return load()
    if name not in cache:
        cache[name] = load()
    return cache[name]


def _overrides():
    from .models import SiteText

    return _cached("texts", lambda: {(lang, key): value for lang, key, value in SiteText.objects.values_list("language", "key", "value")})


def _translations():
    from .models import SiteTranslation

    return _cached("translations", lambda: dict(SiteTranslation.objects.values_list("digest", "value")))


def digest(source):
    return hashlib.sha256(source.encode()).hexdigest()


def fill(text, values):
    """{nom} o'rniga qiymat qo'yadi. Noma'lum belgi o'zgarishsiz qoladi: admin xato yozsa ham sahifa ishlayveradi."""
    return PLACEHOLDER.sub(lambda m: str(values[m[1]]) if m[1] in values else m[0], text) if values else text


def _plural(text, values):
    """Ruscha «вопрос|вопроса|вопросов»: n ga mos shakl, n berilmasa oxirgisi."""
    forms = text.split("|")
    if len(forms) != 3:
        return text
    try:
        n = abs(round(float(values["n"])))
    except (KeyError, TypeError, ValueError):
        return forms[2]
    if n % 10 == 1 and n % 100 != 11:
        return forms[0]
    return forms[1] if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else forms[2]


def default_text(key, /, lang=UZ, **values):
    """Admin o'zgartirishini hisobga olmagan asl matn."""
    return fill(_plural(RU_TEXTS[key], values) if lang == RU else to_new(DEFAULTS[key]), values)


def get_text(key, /, **values):
    """Joriy tildagi matn: admin yozgani, bo'lmasa standart matn."""
    default = DEFAULTS[key]          # noma'lum kalit — dasturchi xatosi, darhol ko'rinsin
    if language() == RU:
        return fill(_plural(_overrides().get((RU, key)) or RU_TEXTS[key], values), values)
    return fill(to_new(_overrides().get((UZ, key)) or default), values)


def all_versions(key, /, **values):
    """Matnning ikkala tildagi, admin o'zgartirgan, asl va eski yozuvdagi ko'rinishlari: shu xabar avval yuborilganmi — shundan bilinadi."""
    out = {fill(DEFAULTS[key], values), fill(_overrides().get((UZ, key)) or DEFAULTS[key], values)}
    for lang in (UZ, RU):
        with override(lang):
            out |= {get_text(key, **values), default_text(key, lang, **values)}
    return out


lazy_text = lazy(get_text, str)      # bildirishnoma uchun: matn oluvchining tilida tayyorlanadi (community/notify.py)


def tr(text, /, **values):
    """Kodda yoki bazada o'zbekcha yozilgan matn joriy tilda. Ruschasi bo'lmasa — o'zbekchasi."""
    source = str(text)
    if not source:
        return text
    found = None
    if language() == RU:
        found = _translations().get(digest(source)) or RU_BY_SOURCE.get(source)
        if found is None and CYRILLIC.search(source):
            return text
    if found is not None:
        found = fill(_plural(found, values), values)
        return mark_safe(found) if hasattr(text, "__html__") else found
    if language() == UZ:
        source = next((uz for start, uz in UZ_FALLBACKS.items() if source.startswith(start)), source)
    if hasattr(text, "__html__"):
        return mark_safe(fill(to_new_html(source), values))       # shablondagi {% tr %} matni; qiymatlarni teg o'zi himoyalaydi
    return fill(to_new(source), values)


def tr_html(html):
    """Bazadagi formatlangan matn (blok, forma tavsifi) joriy tilda."""
    if language() == RU:
        found = _translations().get(digest(html or ""))
        if found:
            return found
    return to_new_html(html or "")


def word(text):
    """Kodda yozilgan nomning (rol, tur, forma maydoni) admin o'zgartirgan, joriy tildagi ko'rinishi."""
    key = WORD_KEYS.get(str(text))
    return get_text(key) if key else tr(text)


def word_choices(choices):
    return [(value, word_choices(label) if isinstance(label, (list, tuple)) else word(label)) for value, label in choices]


def display(field):
    """Modelda: get_role_display = display("role") — tanlov nomini admin o'zgartirgan ko'rinishda qaytaradi."""
    def method(self):
        value = getattr(self, field)
        return word(dict(self._meta.get_field(field).flatchoices).get(value, value))
    return method
