"""Kurs materiallarining ikki tildagi matni: o'zbekchasi va ixtiyoriy ruschasi.

Modelda: title = BilingualCharField(...), title_ru = models.CharField(..., blank=True), modelning o'zi BilingualModel'dan.
Shundan keyin course.title sayt tilidagi matnni beradi: ruscha saytda title_ru, u bo'sh bo'lsa title (va aksincha). Shuning uchun
sahifalarda, bildirishnomalarda va havolalarda hech narsa yozish shart emas, yangi sahifa ham o'zi to'g'ri tilda chiqadi.

Bazaga yozish, forma va tekshiruvlar doim ustunning o'zi bilan ishlaydi. Kodda ustunning o'zi kerak bo'lsa (nusxa olish, javobni
tekshirish, takrorni topish, bulk_update) — originals() ichida o'qing yoki original(obj, "title"). course.title = "..." o'zbekchasini o'zgartiradi.
Bazadan to'g'ridan-to'g'ri olingan qiymat (values, order_by, filter) har doim o'zbekcha ustunniki.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from django.db import models
from django.db.models.query_utils import DeferredAttribute
from django.utils.functional import lazy

from .texts import RU, UZ, language

SUFFIX = "_ru"
_as_stored = ContextVar("bilingual_as_stored", default=False)


@contextmanager
def originals():
    """Shu blok ichida (yoki @originals() qo'yilgan funksiyada) maydonlar tilga qaramay ustundagi qiymatini beradi."""
    token = _as_stored.set(True)
    try:
        yield
    finally:
        _as_stored.reset(token)


def original(obj, name):
    with originals():
        return getattr(obj, name)


def both(obj, name):
    """Ikkala tildagi matn, bo'shlarisiz."""
    with originals():
        return [text for text in (getattr(obj, name), getattr(obj, name + SUFFIX)) if text]


# Bildirishnoma uchun: matn yuborgan odamning emas, oluvchining tilida chiqadi (lazy_text bilan birga ishlatiladi)
lazy_field = lazy(lambda obj, name="title": getattr(obj, name), str)


class _InSiteLanguage(DeferredAttribute):
    def __get__(self, instance, cls=None):
        if instance is None:
            return self
        value = super().__get__(instance, cls)
        if _as_stored.get() or language() != RU and value:
            return value
        return getattr(instance, self.field.attname + SUFFIX) or value

    def __set__(self, instance, value):
        instance.__dict__[self.field.attname] = value


class _BilingualField:
    descriptor_class = _InSiteLanguage

    def pre_save(self, instance, add):
        return original(instance, self.attname)

    def value_from_object(self, obj):
        return original(obj, self.attname)

    def deconstruct(self):
        """Migratsiyada oddiy maydon: bazada farqi yo'q."""
        name, _, args, kwargs = super().deconstruct()
        return name, f"django.db.models.{type(self).__mro__[2].__name__}", args, kwargs


class BilingualCharField(_BilingualField, models.CharField):
    pass


class BilingualTextField(_BilingualField, models.TextField):
    pass


class BilingualModel(models.Model):
    class Meta:
        abstract = True

    def full_clean(self, *args, **kwargs):
        with originals():
            super().full_clean(*args, **kwargs)

    def validate_unique(self, *args, **kwargs):
        with originals():
            super().validate_unique(*args, **kwargs)

    def validate_constraints(self, *args, **kwargs):
        with originals():
            super().validate_constraints(*args, **kwargs)

    def refresh_from_db(self, *args, **kwargs):
        with originals():
            super().refresh_from_db(*args, **kwargs)


# ------------------------------------------------------------------ Forma
class BilingualFormMixin:
    """Ruscha maydonni (title_ru) o'zbekchasidan keyin qo'yadi. Sahifada «O'zbekcha / Ruscha» tugmalari paydo bo'ladi:
    templates/partials/language_switch.html va assets/src/languages.js. Tugma bosilganda shu tilning maydonlari ko'rinadi."""

    def pair_languages(self):
        """Maydonlar tayyor bo'lgach chaqiriladi."""
        order = []
        for name, field in self.fields.items():
            if name.endswith(SUFFIX) and name[:-len(SUFFIX)] in self.fields:
                continue
            order.append(name)
            if pair := self.fields.get(name + SUFFIX):
                field.written_in, pair.written_in = UZ, RU
                pair.label, pair.required = field.label, False
                if not pair.help_text:
                    pair.help_text = field.help_text
                if placeholder := field.widget.attrs.get("placeholder"):
                    pair.widget.attrs.setdefault("placeholder", placeholder)
                order.append(name + SUFFIX)
        self.order_fields(order)
