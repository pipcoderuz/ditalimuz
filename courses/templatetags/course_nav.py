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
        links = [link(t["topic"], "📄", t["access"], t["done"]) for t in row["topics"]]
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
            "done": len(state.done_topics), "show_progress": state.enrolled and total > 0, "can_search": state.enrolled and course.is_published}


@register.inclusion_tag("courses/_course_tabs.html", takes_context=True)
def course_tabs(context, course, active):
    """{% course_tabs course "students" %} — kurs bo'limlari: o'qituvchi istalgan bo'limdan boshqasiga kurs sahifasiga qaytmasdan o'tadi."""
    user = context["user"]
    waiting = only_visible(Submission.objects.filter(assignment__course=course, status="submitted"), user, "assignment__course").values("assignment", "student").distinct().count()
    waiting += only_visible(OpenAnswer.objects.filter(question__course=course, status="submitted"), user, "question__course").count()
    rows = [("view", "build.kursni_korish", course.get_absolute_url(), 0)]
    rows += [(key, text, reverse(name, args=[course.slug]), count) for key, text, name, count in [
        ("structure", "course.modul_va_mavzular", "courses:structure", 0),
        ("grading", "common.baholash", "assessments:desk_course", waiting),
        ("students", "common.talabalar", "courses:students", 0),
        ("stats", "numbers.statistika", "analytics:course_analytics", 0),
        ("groups", "people.groups_tab", "courses:groups", 0),
        ("competencies", "common.kompetensiyalar", "courses:competencies", 0),
        ("bank", "", "assessments:bank", 0),
        ("achievements", "common.yutuqlar", "gamification:achievements", 0),
        ("info", "course.kurs_malumotlari", "courses:course_edit", 0),
    ] if key != "groups" or course.can_own(user)]
    return {"active": active, "tabs": [{"key": k, "label": get_text(t) if t else tr("Savollar banki"), "url": u, "count": n} for k, t, u, n in rows]}
