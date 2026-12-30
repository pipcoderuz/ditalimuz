from django import template
from django.urls import reverse

from assessments.models import OpenAnswer, Submission
from assessments.practice import mistakes, summary
from courses.access import CourseState, only_visible
from courses.services import build_outline
from design.texts import get_text, tr

register = template.Library()


@register.inclusion_tag("courses/sidebar.html", takes_context=True)
def course_sidebar(context, course, current):
    """{% course_sidebar course topic %} — chapdan ochiladigan kurs menyusi: modullar, mavzular, modul testlari va kurs yakuni.

    current — ochiq turgan mavzu, test, topshiriq yoki "practice" (xatolar ustida mashq). Mavzu ichidagi test/topshiriqda o'sha mavzu belgilanadi.
    """
    user = context["user"]
    state = context.get("state") or CourseState(user, course)
    manage = course.can_manage(user)
    active = getattr(current, "topic", None) or current

    def link(obj, icon, access, done=False):
        return {"title": obj.title, "url": obj.get_absolute_url() if access else "", "done": done, "icon": icon,
                "reason": access.reason, "active": obj == active}

    modules = []
    for row in build_outline(state):
        links = [link(t["topic"], "📄" if t["topic"].is_open else "✏️", t["access"], t["done"]) for t in row["topics"]]
        if manage or not state.staff:      # begona o'qituvchi test va topshiriqlarni ocholmaydi
            links += [link(q["quiz"], "📝", q["access"], q["passed"]) for q in row["quizzes"]]
            links += [link(a["assignment"], "💻", a["access"], a["passed"]) for a in row["assignments"]]
        modules.append({"module": row["module"], "links": links, "passed": row["passed"], "open": any(x["active"] for x in links)})

    pretest, final = [], []
    if manage or not state.staff:
        if state.pretest:
            pretest.append(link(state.pretest, "🧭", state.quiz_access(state.pretest), not state.staff and state.pretest_done))
        if state.final_quiz:
            final.append(link(state.final_quiz, "📝", state.final_access(), state.final_quiz.id in state.passed_quizzes))
        if state.final_assignment:
            final.append(link(state.final_assignment, "🏁", state.final_access(), state.final_assignment.id in state.passed_assignments))
    practice = None
    if state.enrolled:
        left = summary(mistakes(user, course))["left"]
        if left or current == "practice":
            practice = {"title": get_text("practice.title"), "url": reverse("assessments:practice", args=[course.slug]), "left": left, "active": current == "practice"}
    total = sum(len(m.topics.all()) for m in state.modules)
    return {"course": course, "modules": modules, "pretest": pretest, "final": final, "practice": practice, "total": total,
            "done": len(state.done_topics), "show_progress": state.enrolled and total > 0, "can_search": state.enrolled and course.is_published and not state.previewing}


# Kurs bo'limlari: beshta yorliq, ostida shu yorliqning sahifalari. Kursning yangi boshqaruv sahifasi shu yerdagi guruhlardan biriga qo'shiladi.
# (kalit, nomi, url nomi); nomi — admin o'zgartira oladigan yozuv kaliti yoki tr() matni
COURSE_TABS = [
    ("Kurs", [("view", "build.kursni_korish", "courses:course_detail"), ("info", "course.kurs_malumotlari", "courses:course_edit")]),
    ("Tarkib", [("structure", "course.modul_va_mavzular", "courses:structure"), ("bank", "Savollar banki", "assessments:bank"),
                ("competencies", "common.kompetensiyalar", "courses:competencies"), ("achievements", "common.yutuqlar", "gamification:achievements")]),
    ("common.baholash", [("grading", "common.baholash", "assessments:desk_course")]),
    ("common.talabalar", [("students", "common.talabalar", "courses:students"), ("groups", "people.groups_tab", "courses:groups")]),
    ("numbers.statistika", [("stats", "numbers.statistika", "analytics:course_analytics")]),
]
OWNER_ONLY = {"groups"}


@register.inclusion_tag("courses/_course_tabs.html", takes_context=True)
def course_tabs(context, course, active):
    """{% course_tabs course "students" %} — kurs bo'limlari: o'qituvchi istalgan bo'limdan boshqasiga kurs sahifasiga qaytmasdan o'tadi."""
    user, owner = context["user"], course.can_own(context["user"])
    waiting = only_visible(Submission.objects.filter(assignment__course=course, status="submitted"), user, "assignment__course").values("assignment", "student").distinct().count()
    waiting += only_visible(OpenAnswer.objects.filter(question__course=course, status="submitted"), user, "question__course").count()

    def label(name):
        return get_text(name) if "." in name else tr(name)

    tabs, pages = [], []
    for name, rows in COURSE_TABS:
        links = [{"key": key, "label": label(text), "url": reverse(url, args=[course.slug])} for key, text, url in rows if owner or key not in OWNER_ONLY]
        here = any(x["key"] == active for x in links)
        tabs.append({"label": label(name), "url": links[0]["url"], "active": here, "count": waiting if links[0]["key"] == "grading" else 0})
        if here and len(links) > 1:
            pages = links
    return {"course": course, "active": active, "tabs": tabs, "pages": pages, "request": context["request"]}
