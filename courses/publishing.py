"""Mavzuni talabalarga ochish: yangi mavzu qoralama bo'ladi, o'qituvchi uni hozir yoki belgilangan vaqtda ochadi.

Topic.publish_at bo'sh — qoralama; kelajakda — vaqti kelganda o'zi ochiladi (hech qanday xizmat kerak emas, chunki ko'rinish shu vaqt
bilan solishtiriladi). «Yangi dars» xabari esa open_due() da yuboriladi: uni saytga kirgan istalgan odamning so'rovi (middleware) yoki
Telegram xizmati chaqiradi. Kechasi ochilgan mavzuning xabari ertalab boradi. announced xabar ikki marta ketmasligini ta'minlaydi.
"""
import logging

from django.core.cache import cache
from django.utils import timezone

from community.notify import notify_many
from design.bilingual import lazy_field
from design.texts import lazy_text

from .models import Topic, TopicOpening, TopicProgress

log = logging.getLogger(__name__)
DAY_START, DAY_END = 7, 22
EVERY = 60          # soniya: vaqti kelgan mavzular shundan tez-tez tekshirilmaydi


def announce(course, topics):
    """Ochilgan mavzular haqida bitta bildirishnoma. Avval xabar qilingani yoki hali ochilmagani o'tkazib yuboriladi."""
    fresh = [t for t in topics if t.is_open and Topic.objects.filter(pk=t.pk, announced=False).update(announced=True)]
    if not fresh or not course.is_published:
        return
    students = [e.student for e in course.enrollments.current().select_related("student")]
    if len(fresh) == 1:
        notify_many(students, lazy_text("notice.yangi_dars_qoshildi", mavzu=lazy_field(fresh[0]), kurs=lazy_field(course)), fresh[0].get_absolute_url())
    else:
        notify_many(students, lazy_text("notice.yangi_darslar_qoshildi", soni=len(fresh), n=len(fresh), kurs=lazy_field(course)), course.get_absolute_url())


def set_opening(topic, at):
    """at — ochilish payti yoki None (qoralama). Hozir ochilsa, talabalar xabar oladi."""
    topic.publish_at = at
    topic.save(update_fields=["publish_at"])
    if topic.is_open:
        announce(topic.module.course, [topic])
    else:
        Topic.objects.filter(pk=topic.pk).update(announced=False)


def can_hide(topic):
    """Talaba ochib ko'rgan mavzu qoralamaga qaytmaydi: uning natijasi va progressi yo'qolib qolardi."""
    return not (TopicOpening.objects.filter(topic=topic).exists() or TopicProgress.objects.filter(topic=topic).exists())


def open_due(now=None):
    """Vaqti kelib ochilgan mavzular haqida xabar beradi."""
    now = now or timezone.now()
    if not DAY_START <= timezone.localtime(now).hour < DAY_END:
        return
    by_course = {}
    for topic in Topic.objects.filter(announced=False, publish_at__lte=now).select_related("module__course").order_by("module__order", "order", "pk"):
        by_course.setdefault(topic.module.course, []).append(topic)
    for course, topics in by_course.items():
        announce(course, topics)


def due_middleware(get_response):
    def middleware(request):
        if request.user.is_authenticated and cache.add("topics-due", 1, EVERY):
            try:
                open_due()
            except Exception:                    # xabar yuborilmasa ham sahifa ochilsin
                log.exception("Yangi darslar haqida xabar")
        return get_response(request)
    return middleware
