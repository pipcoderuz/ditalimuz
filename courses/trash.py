"""Savat: o'chirilgan modul, mavzu, test, topshiriq va ochiq savol DAYS kun natijalari bilan saqlanadi va qaytarilishi mumkin.

O'chirilganda yozuvlar joyida qoladi, faqat `trash` maydoniga belgi qo'yiladi — menejerlar (courses/live.py) ularni hech qayerda
ko'rsatmaydi. Mavzu bilan birga uning testlari, topshiriqlari va savollari ham bitta belgi oladi va birga qaytadi.
Muddati o'tganlar butunlay o'chadi: navbatdagi o'chirishda, savat ochilganda va Telegram xizmati ishlaganda.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.richtext import excerpt
from assessments.models import Assignment, Attempt, OpenAnswer, OpenQuestion, Quiz, Submission
from design.bilingual import originals
from design.texts import get_text, tr

from .models import Module, Topic, TrashItem

DAYS = 30
KINDS = {Module: "module", Topic: "topic", Quiz: "quiz", Assignment: "assignment", OpenQuestion: "question"}
MODELS = {kind: model for model, kind in KINDS.items()}
WORKS = (("test natijasi", Attempt, "quiz"), ("topshirilgan ish", Submission, "assignment"), ("ochiq savolga javob", OpenAnswer, "question"))


def _inside(obj):
    """Obyekt bilan birga savatga tushadigan yozuvlar (alohida, avvalroq o'chirilganlarisiz)."""
    if isinstance(obj, Module):
        topics = Topic.objects.filter(module=obj)
        items = Q(module=obj) | Q(topic__module=obj)
        return [Module.objects.filter(pk=obj.pk), topics, Quiz.objects.filter(items), Assignment.objects.filter(items), OpenQuestion.objects.filter(topic__module=obj)]
    if isinstance(obj, Topic):
        return [Topic.objects.filter(pk=obj.pk), *(model.objects.filter(topic=obj) for model in (Quiz, Assignment, OpenQuestion))]
    return [type(obj).objects.filter(pk=obj.pk)]


@transaction.atomic
@originals()
def move(obj, user):
    """Savatga soladi. Talabalarning ishi va bahosi o'chmaydi."""
    course = obj.module.course if isinstance(obj, Topic) else obj.course
    title = excerpt(obj.text, 14) if isinstance(obj, OpenQuestion) else obj.title
    item = TrashItem.objects.create(course=course, kind=KINDS[type(obj)], title=title[:200], deleted_by=user)
    for rows in _inside(obj):
        rows.update(trash=item)
    purge()
    return item


def _main(item):
    return MODELS[item.kind].everything.filter(trash=item).first()


def why_not(item):
    """Hozir qaytarib bo'lmaslik sababi yoki bo'sh satr."""
    obj = _main(item)
    if obj is None:
        return get_text("trash.topilmadi")
    module, topic = getattr(obj, "module", None), getattr(obj, "topic", None)
    parent = next((p for p in (topic, module) if p and p.trash_id), None)
    if parent:
        return get_text("trash.avval_joyini", nomi=parent.title)
    if item.kind in ("quiz", "assignment") and obj.kind in ("pretest", "final") and type(obj).objects.filter(course=obj.course_id, kind=obj.kind).exists():
        return get_text("trash.orni_band", nomi=obj.get_kind_display())
    return ""


@transaction.atomic
def restore(item):
    """Hamma narsani natijalari bilan joyiga qaytaradi. Bo'lmasa — sababi."""
    TrashItem.objects.select_for_update().filter(pk=item.pk).first()
    if reason := why_not(item):
        return reason
    for model in MODELS.values():
        model.everything.filter(trash=item).update(trash=None)
    item.delete()
    return ""


def purge(now=None):
    """Muddati o'tganlarni butunlay o'chiradi."""
    for item in TrashItem.objects.filter(deleted_at__lt=(now or timezone.now()) - timedelta(days=DAYS)):
        item.delete()


def contents(course):
    """Savat sahifasi: har yozuv, unda nechta natija borligi va necha kun qolgani."""
    purge()
    rows = []
    for item in course.trash.select_related("deleted_by"):
        works = [(tr(name, n=n), n) for name, model, field in WORKS if (n := model.everything.filter(**{f"{field}__trash": item}).count())]
        left = DAYS - (timezone.now() - item.deleted_at).days
        rows.append({"item": item, "works": works, "left": left, "until": item.deleted_at + timedelta(days=DAYS)})
    return rows
