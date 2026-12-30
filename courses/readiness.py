"""Nashrdan oldingi tekshiruv: talaba kelganda yarim qolgan ko'rinadigan joylar.

Qoralama mavzular alohida sanab o'tiladi, ichi esa tekshirilmaydi: ular ochilmaguncha talabaga chiqmaydi. Vaqti belgilangani o'zi
ochiladi, shuning uchun oddiy mavzudek tekshiriladi.
Ro'yxat to'xtatmaydi, ogohlantiradi: o'qituvchi «Baribir nashr qilish»ni bosishi mumkin (courses/manage.py: course_check, course_publish).
"""
from django.db.models import Q
from django.urls import reverse
from django.utils.http import urlencode

from accounts.richtext import excerpt
from assessments.bank import has_questions
from design.bilingual import SUFFIX, originals
from design.texts import tr


def _lacks(obj, *names):
    """O'zbekchasi bor, ruschasi yo'q."""
    return any(getattr(obj, name) and not getattr(obj, name + SUFFIX) for name in names)


@originals()
def _untranslated(course, modules, quizzes, assignments, questions):
    """[(obyekt, tahrirlash manzili)] — ruschasi to'liq bo'lmagan joylar. Kursda hech narsa ruscha yozilmagan bo'lsa, u bir tilli: ro'yxat bo'sh.

    Variant va mezonlar sanalmaydi: ko'pi son, kod yoki ikkala tilda bir xil so'z bo'ladi."""
    topics = [t for m in modules for t in m.topics.all() if not t.is_draft]
    asked = {q: list(q.questions.all()) for q in quizzes}
    rows = [(course, ("title", "description"), "courses:course_edit", course.slug)]
    rows += [(m, ("title", "description"), "courses:module_edit", m.pk) for m in modules]
    rows += [(t, ("title", "content"), "courses:topic_edit", t.pk) for t in topics]
    rows += [(q, ("title", "description"), "assessments:quiz_edit", q.pk) for q in quizzes]
    rows += [(x, ("text", "explanation"), "assessments:question_edit", x.pk) for found in asked.values() for x in found]
    rows += [(a, ("title", "description"), "assessments:assignment_edit", a.pk) for a in assignments]
    rows += [(q, ("text",), "assessments:open_question_edit", q.pk) for q in questions]
    if not any(getattr(obj, name + SUFFIX) for obj, names, _, _ in rows for name in names):
        return []
    return [(obj, reverse(url, args=[key])) for obj, names, url, key in rows if _lacks(obj, *names)]


def gaps(course, drafts=True):
    """[{"title", "rows": [{"label", "place", "url"}]}] — faqat topilgan kamchiliklar. drafts — qoralama mavzular ham sanalsinmi."""
    structure = reverse("courses:structure", args=[course.slug])
    check = reverse("courses:course_check", args=[course.slug])
    ready = [Q(topic__isnull=True) | Q(topic__publish_at__isnull=False)]          # qoralama mavzudagi ishlarsiz
    quizzes = list(course.quizzes.filter(*ready).select_related("module", "topic__module", "course").prefetch_related("questions"))
    assignments = list(course.assignments.filter(*ready).select_related("module", "topic__module", "course").prefetch_related("criteria"))
    questions = list(course.open_questions.filter(*ready).select_related("topic"))
    modules = list(course.modules.prefetch_related("topics__files"))
    busy_topics = {x.topic_id for x in [*quizzes, *assignments, *questions]}
    busy_modules = {x.module_id for x in [*quizzes, *assignments]}

    def row(label, place="", url=structure):
        return {"label": label, "place": place, "url": url}

    def around(item):
        return item.topic.title if item.topic_id else item.module.title if item.module_id else ""

    def named(obj):
        return excerpt(obj.text, 12) if hasattr(obj, "text") else obj.title

    def inside(obj):
        if getattr(obj, "quiz_id", None):
            return obj.quiz.title
        return obj.module.title if hasattr(obj, "content") else "" if obj == course or not hasattr(obj, "topic_id") else around(obj)

    russian = _untranslated(course, modules, quizzes, assignments, questions)
    found = [
        (tr("Kursda hali modul yo'q"), [] if modules else [row(course.title)]),
        (tr("Bo'sh modul"), [row(m.title, url=f"{structure}#modul-{m.pk}") for m in modules if not m.topics.all() and m.pk not in busy_modules]),
        (tr("Bo'sh mavzu"), [row(t.title, m.title, f"{reverse('courses:topic_edit', args=[t.pk])}?next={check}")
                             for m in modules for t in m.topics.all() if not t.is_draft and not t.has_material and t.pk not in busy_topics]),
        (tr("Qoralama mavzu: talabalarga ko'rinmaydi"), [row(t.title, m.title, f"{structure}#modul-{m.pk}") for m in modules for t in m.topics.all() if drafts and t.is_draft]),
        (tr("Savolsiz test"), [row(q.title, around(q), q.get_absolute_url()) for q in quizzes if not has_questions(q)]),
        (tr("Muddatsiz topshiriq"), [row(a.title, around(a), reverse("assessments:assignment_edit", args=[a.pk])) for a in assignments
                                     if not (a.due_amount and a.topic_id) and not a.effective_due]),
        (tr("Baholash mezoni yo'q topshiriq"), [row(a.title, around(a), reverse("assessments:assignment_edit", args=[a.pk])) for a in assignments
                                                if not a.criteria.all()]),
        (tr("Matni yo'q savol"), [row(q.topic.title, url=reverse("assessments:open_question_edit", args=[q.pk])) for q in questions if not excerpt(q.text)]),
        (tr("Ruschasi yozilmagan"), [row(named(obj), inside(obj), f"{url}?{urlencode({'til': 'ru', 'next': check})}") for obj, url in russian]),
    ]
    return [{"title": title, "rows": rows} for title, rows in found if rows]


def count(found):
    return sum(len(group["rows"]) for group in found)
