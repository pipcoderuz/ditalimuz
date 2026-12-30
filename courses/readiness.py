"""Nashrdan oldingi tekshiruv: talaba kelganda yarim qolgan ko'rinadigan joylar.

Qoralama mavzular alohida sanab o'tiladi, ichi esa tekshirilmaydi: ular ochilmaguncha talabaga chiqmaydi. Vaqti belgilangani o'zi
ochiladi, shuning uchun oddiy mavzudek tekshiriladi.
Ro'yxat to'xtatmaydi, ogohlantiradi: o'qituvchi «Baribir nashr qilish»ni bosishi mumkin (courses/manage.py: course_check, course_publish).
"""
from django.db.models import Q
from django.urls import reverse

from accounts.richtext import excerpt
from assessments.bank import has_questions
from design.texts import tr


def has_material(topic):
    """Mavzuda o'qiladigan yoki ko'riladigan narsa bormi: matn, video yoki fayl."""
    return bool(topic.content or topic.video_url or topic.video_file or topic.files.all())


def gaps(course, drafts=True):
    """[{"title", "rows": [{"label", "place", "url"}]}] — faqat topilgan kamchiliklar. drafts — qoralama mavzular ham sanalsinmi."""
    structure = reverse("courses:structure", args=[course.slug])
    check = reverse("courses:course_check", args=[course.slug])
    ready = [Q(topic__isnull=True) | Q(topic__publish_at__isnull=False)]          # qoralama mavzudagi ishlarsiz
    quizzes = list(course.quizzes.filter(*ready).select_related("module", "topic__module", "course"))
    assignments = list(course.assignments.filter(*ready).select_related("module", "topic__module", "course").prefetch_related("criteria"))
    questions = list(course.open_questions.filter(*ready).select_related("topic"))
    modules = list(course.modules.prefetch_related("topics__files"))
    busy_topics = {x.topic_id for x in [*quizzes, *assignments, *questions]}
    busy_modules = {x.module_id for x in [*quizzes, *assignments]}

    def row(label, place="", url=structure):
        return {"label": label, "place": place, "url": url}

    def around(item):
        return item.topic.title if item.topic_id else item.module.title if item.module_id else ""

    found = [
        (tr("Kursda hali modul yo'q"), [] if modules else [row(course.title)]),
        (tr("Bo'sh modul"), [row(m.title, url=f"{structure}#modul-{m.pk}") for m in modules if not m.topics.all() and m.pk not in busy_modules]),
        (tr("Bo'sh mavzu"), [row(t.title, m.title, f"{reverse('courses:topic_edit', args=[t.pk])}?next={check}")
                             for m in modules for t in m.topics.all() if not t.is_draft and not has_material(t) and t.pk not in busy_topics]),
        (tr("Qoralama mavzu: talabalarga ko'rinmaydi"), [row(t.title, m.title, f"{structure}#modul-{m.pk}") for m in modules for t in m.topics.all() if drafts and t.is_draft]),
        (tr("Savolsiz test"), [row(q.title, around(q), q.get_absolute_url()) for q in quizzes if not has_questions(q)]),
        (tr("Muddatsiz topshiriq"), [row(a.title, around(a), reverse("assessments:assignment_edit", args=[a.pk])) for a in assignments
                                     if not (a.due_amount and a.topic_id) and not a.effective_due]),
        (tr("Baholash mezoni yo'q topshiriq"), [row(a.title, around(a), reverse("assessments:assignment_edit", args=[a.pk])) for a in assignments
                                                if not a.criteria.all()]),
        (tr("Matni yo'q savol"), [row(q.topic.title, url=reverse("assessments:open_question_edit", args=[q.pk])) for q in questions if not excerpt(q.text)]),
    ]
    return [{"title": title, "rows": rows} for title, rows in found if rows]


def count(found):
    return sum(len(group["rows"]) for group in found)
