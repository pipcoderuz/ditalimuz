from django import template
from django.urls import reverse

from assessments.practice import mistakes, summary
from courses.access import CourseState
from courses.services import build_outline
from design.texts import get_text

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
            "done": len(state.done_topics), "show_progress": state.enrolled and total > 0}
