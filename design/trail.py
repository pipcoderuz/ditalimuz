"""Sahifa yo'li: «Bosh sahifa / Kurslar / Python asoslari / 1-modul / Ro'yxatlar» — har sahifa tepasida chiqadi (base.html).

Yangi sahifa qo'shilganda PAGES ga bitta qator kiritiladi: url nomi -> yo'lni qaytaradigan funksiya (test ro'yxatda yo'q sahifani ushlaydi).
Yo'l sahifaning joyini bildiradi. Foydalanuvchi aslida qaysi sahifadan kelganini «Orqaga» tugmasi eslab qoladi (assets/src/trail.js),
u bilmasa — yo'ldagi oldingi bo'g'inga olib boradi.

FORMS dagi sahifalar (tahrirlash, yangi, o'chirish) qaytish joyi bo'lmaydi: saqlangandan keyin «Orqaga» formaga qaytarmaydi.
"""
from django.shortcuts import get_object_or_404
from django.urls import reverse

from .panel import PANEL_NAV
from .texts import get_text, tr


class Step:
    __slots__ = ("label", "url")

    def __init__(self, label, url=""):
        self.label, self.url = label, url


class Page:
    """Sahifa so'rovi: obyektlar view bergan kontekstdan, u yerda bo'lmasa bazadan olinadi."""

    def __init__(self, context, match):
        self.context, self.user = context, context["request"].user
        self.kwargs, self.query = match.kwargs, context["request"].GET
        self.loaded = {}

    def get(self, name, model, related=(), **lookup):
        found = self.context.get(name)
        if isinstance(found, model) and all(str(getattr(found, k)) == str(v) for k, v in lookup.items()):
            return found
        if name not in self.loaded:
            self.loaded[name] = get_object_or_404(model.objects.select_related(*related), **lookup)
        return self.loaded[name]

    def course(self):
        from courses.models import Course

        return self.get("course", Course, slug=self.kwargs["slug"])

    def item(self, name, model_name, related=()):
        from django.apps import apps

        return self.get(name, apps.get_model(model_name), related, pk=self.kwargs["pk"])

    def shown(self, name):
        """Tahrirlash formasida xato bo'lsa, obyektda saqlanmagan nom turadi — yo'lda avvalgisi ko'rinsin."""
        return self.context.get(name) or ""


# ------------------------------------------------------------------ bo'g'inlar
def text(key, name="", *args, **values):
    return Step(get_text(key, **values), reverse(name, args=args) if name else "")


def courses(p):
    return [text("courses.title", "courses:course_list")]


def in_course(p, course, title=""):
    return [*courses(p), Step(title or course.title, course.get_absolute_url())]


def in_module(p, module):
    return [*in_course(p, module.course), Step(module.title, module.get_absolute_url())]


def in_topic(p, topic):
    return [*in_module(p, topic.module), Step(topic.title, topic.get_absolute_url())]


def around(p, item):
    """Test, topshiriq yoki savol turgan joy: mavzu, modul yoki kursning o'zi."""
    if item.topic_id:
        return in_topic(p, item.topic)
    return in_module(p, item.module) if getattr(item, "module_id", None) else in_course(p, item.course)


def in_item(p, item):
    return [*around(p, item), Step(item.title, item.get_absolute_url())]


def in_bank(p, course):
    return [*in_course(p, course), Step(tr("Savollar banki"), reverse("assessments:bank", args=[course.slug]))]


def in_panel(p, name=""):
    """Boshqaruv bo'limi: nomi chap menyudagidek."""
    steps = [Step(tr("Boshqaruv"), reverse("accounts:admin_panel"))]
    label = next((label for _, rows in PANEL_NAV for label, _, url_name, _ in rows if url_name == name), "")
    return [*steps, Step(tr(label), reverse(name))] if label else steps


# ------------------------------------------------------------------ sahifalar
def _course_part(key):
    return lambda p: [*in_course(p, p.course(), p.shown("course_title")), text(key)]


def _students_part(label):
    return lambda p: [*in_course(p, p.course()), text("common.talabalar", "courses:students", p.kwargs["slug"]), Step(tr(label))]


def _roster(p):
    return [*in_course(p, p.course()), text("common.talabalar", "courses:students", p.kwargs["slug"]),
            Step(tr("Talaba qo'shish"), reverse("courses:invites", args=[p.kwargs["slug"]])), Step(tr("Ro'yxatdan qo'shish"))]


def _panel(name):
    return lambda p: in_panel(p, name)


def _plain(key):
    return lambda p: [text(key)]


def _module(p):
    return p.item("module", "courses.Module", ("course",))


def _topic(p):
    return p.item("topic", "courses.Topic", ("module__course",))


def _quiz(p):
    return p.item("quiz", "assessments.Quiz", ("course", "module__course", "topic__module__course"))


def _assignment(p):
    return p.item("assignment", "assessments.Assignment", ("course", "module__course", "topic__module__course"))


def _open_question(p):
    return p.item("q", "assessments.OpenQuestion", ("course", "topic__module__course"))


def _submission(p):
    return p.item("sub", "assessments.Submission", ("assignment__course", "assignment__module__course", "assignment__topic__module__course", "student"))


def _structure(p, course, *more):
    """Tuzilish sahifasidan ochiladigan formalar."""
    return [*in_course(p, course), text("course.modul_va_mavzular", "courses:structure", course.slug), *more]


def _new_item(key):
    """Yangi test yoki topshiriq: ?mavzu= yoki ?modul= qayerga qo'shilayotganini bildiradi."""
    def build(p):
        from courses.models import Module, Topic

        course = p.course()
        topic, module = p.query.get("mavzu", ""), p.query.get("modul", "")
        if topic.isdecimal() and (found := Topic.objects.select_related("module__course").filter(pk=topic, module__course=course).first()):
            place = in_topic(p, found)
        elif module.isdecimal() and (found := Module.objects.select_related("course").filter(pk=module, course=course).first()):
            place = in_module(p, found)
        else:
            place = in_course(p, course)
        return [*place, Step(f"{get_text(key)}: {tr('Yangi')}")]
    return build


def _question(p):
    question = p.item("question", "assessments.Question", ("bank", "quiz__course", "quiz__module__course", "quiz__topic__module__course"))
    return [*(in_item(p, question.quiz) if question.quiz_id else in_bank(p, question.bank)), text("quiz_msg.savolni_tahrirlash")]


def _attempt(p):
    attempt = p.item("attempt", "assessments.Attempt", ("quiz__course", "quiz__module__course", "quiz__topic__module__course", "student"))
    name = [Step(attempt.student.display_name)] if attempt.student_id != p.user.pk else []
    return [*in_item(p, attempt.quiz), *name, text("quiz.natija")]


def _work(p):
    sub = _submission(p)
    return [*in_item(p, sub.assignment), Step(sub.student.display_name, sub.get_absolute_url())]


def _student_stats(p):
    if "student_id" not in p.kwargs or not p.user.can_teach:
        return [*in_course(p, p.course()), text("course.statistikam")]
    course, student = p.course(), p.context.get("student")
    return [*in_course(p, course), text("numbers.statistika", "analytics:course_analytics", course.slug),
            Step(student.display_name if student else tr("Talaba"))]


def _desk(p):
    course = p.context.get("course")
    return [text("common.baholash", "assessments:desk"), *([Step(course.title, reverse("assessments:desk_course", args=[course.slug]))] if course else [])]


def _plagiarism(key):
    return lambda p: [text("plagiarism.title", "assessments:plagiarism_list"), text(key)]


def _plagiarism_pair(p):
    group = p.context.get("group")
    n = len(group.works) if group else 0
    return [text("plagiarism.title", "assessments:plagiarism_list"),
            *([Step(get_text("check.students_count", soni=n, n=n), group.url)] if group else []), Step(p.shown("title"))]


def _thread(p):
    return [text("common.forum", "community:thread_list"), Step(p.item("thread", "community.Thread").title)]


def _chat(p):
    place = p.context.get("context")
    if not place or not place.get("course"):
        return [Step(p.shown("title"))]
    return [*(in_topic(p, place["topic"]) if place.get("topic") else in_course(p, place["course"])), text("talk.chat")]


def _profile(p):
    person = p.context.get("person")
    return [text("menu.profile") if person == p.user else Step(person.display_name if person else "")]


def _user_edit(p):
    return [*in_panel(p, "accounts:users"), Step(p.shown("name") or tr("Tahrirlash"))]


def _achievement(p):
    item = p.item("achievement", "gamification.Achievement", ("course",))
    return [*in_course(p, item.course), text("common.yutuqlar", "gamification:achievements", item.course.slug), text("ach.yutuqni_tahrirlash")]


def _with(build, *steps):
    return lambda p: [*build(p), *(s() for s in steps)]


def _label(key):
    return lambda: text(key)


def _word(label):
    return lambda: Step(tr(label))


EDIT, NEW, DELETE = _label("common.tahrirlash"), _word("Yangi"), _label("common.ochirish")

PAGES = {
    # kurslar
    "courses:course_list": courses,
    "courses:course_create": _with(courses, _label("build.yangi_kurs")),
    "courses:my_students": _plain("students.title"),
    "courses:course_detail": lambda p: in_course(p, p.course()),
    "courses:course_edit": _course_part("course.kurs_malumotlari"),
    "courses:structure": _course_part("course.modul_va_mavzular"),
    "courses:trash": lambda p: _structure(p, p.course(), text("trash.title")),
    "courses:course_check": lambda p: _structure(p, p.course(), Step(tr("Nashrdan oldingi tekshiruv"))),
    "courses:competencies": _course_part("common.kompetensiyalar"),
    "courses:competency_edit": lambda p: [*in_course(p, p.item("competency", "courses.Competency", ("course",)).course), text("common.kompetensiyalar")],
    "courses:students": _course_part("common.talabalar"),
    "courses:students_close": lambda p: [*in_course(p, p.course()), text("common.talabalar", "courses:students", p.kwargs["slug"]), text("people.close_title")],
    "courses:invites": _students_part("Talaba qo'shish"),
    "courses:roster_check": _roster,
    "courses:roster_add": _roster,
    "courses:announcements": _course_part("elon.title"),
    "courses:announcement_edit": lambda p: [*in_course(p, p.course()), text("elon.title", "courses:announcements", p.kwargs["slug"]), EDIT()],
    "courses:groups": _course_part("people.groups_tab"),
    "courses:group_create": _course_part("people.groups_tab"),
    "courses:group_save": _course_part("people.groups_tab"),
    "courses:teachers_save": _course_part("people.groups_tab"),
    "courses:course_delete": lambda p: [*in_course(p, p.course()), DELETE()],
    "courses:module_create": lambda p: _structure(p, p.course(), Step(f"{get_text('build.modul')}: {tr('Yangi')}")),
    "courses:module_edit": lambda p: _structure(p, _module(p).course, Step(get_text("course_msg.tahrirlash", modul=_module(p).title))),
    "courses:module_delete": lambda p: _structure(p, _module(p).course, Step(_module(p).title), DELETE()),
    "courses:topic_create": lambda p: [*in_module(p, _module(p)), Step(f"{get_text('talk.mavzu')}: {tr('Yangi')}")],
    "courses:topic_detail": lambda p: in_topic(p, _topic(p)),
    "courses:topic_edit": lambda p: [*in_topic(p, _topic(p)), EDIT()],
    "courses:topic_delete": lambda p: [*in_topic(p, _topic(p)), DELETE()],
    "courses:certificate": _plain("cert.sertifikat"),
    # test va topshiriqlar
    "assessments:desk": _desk,
    "assessments:desk_course": _desk,
    "assessments:quiz_create": _new_item("common.test_2"),
    "assessments:quiz_detail": lambda p: in_item(p, _quiz(p)),
    "assessments:quiz_edit": lambda p: [*in_item(p, _quiz(p)), EDIT()],
    "assessments:quiz_delete": lambda p: [*in_item(p, _quiz(p)), DELETE()],
    "assessments:quiz_take": lambda p: [*in_item(p, _quiz(p)), Step(tr("Test topshirish"))],
    "assessments:question_create": lambda p: [*in_item(p, _quiz(p)), text("quiz_msg.yangi_savol")],
    "assessments:question_edit": _question,
    "assessments:question_regrade": lambda p: [*_question(p)[:-1], text("regrade.title")],
    "assessments:question_import": lambda p: [*in_item(p, _quiz(p)), text("quiz.fayldan_yuklash")],
    "assessments:question_import_preview": lambda p: [
        *in_item(p, _quiz(p)), text("quiz.fayldan_yuklash", "assessments:question_import", p.kwargs["pk"]), text("author.korib_chiqish")],
    "assessments:attempt_result": _attempt,
    "assessments:bank": lambda p: in_bank(p, p.course()),
    "assessments:bank_question_create": lambda p: [*in_bank(p, p.course()), text("quiz_msg.yangi_savol")],
    "assessments:bank_import": lambda p: [*in_bank(p, p.course()), text("quiz.fayldan_yuklash")],
    "assessments:bank_import_preview": lambda p: [
        *in_bank(p, p.course()), text("quiz.fayldan_yuklash", "assessments:bank_import", p.kwargs["slug"]), text("author.korib_chiqish")],
    "assessments:practice": _course_part("practice.title"),
    "assessments:assignment_create": _new_item("common.topshiriq_2"),
    "assessments:assignment_detail": lambda p: in_item(p, _assignment(p)),
    "assessments:assignment_edit": lambda p: [*in_item(p, _assignment(p)), EDIT()],
    "assessments:assignment_delete": lambda p: [*in_item(p, _assignment(p)), DELETE()],
    "assessments:code_check_edit": lambda p: [*in_item(p, _assignment(p)), Step(tr("Avtomatik tekshirish"))],
    "assessments:submission_detail": _work,
    "assessments:submission_grade": _with(_work, _label("common.baholash")),
    "assessments:open_question_create": lambda p: [*in_topic(p, _topic(p)), Step(f"{get_text('check.ochiq_savol')}: {tr('Yangi')}")],
    "assessments:open_question_edit": lambda p: [*around(p, _open_question(p)), text("check.ochiq_savol")],
    "assessments:open_question_delete": lambda p: [*around(p, _open_question(p)), text("check.ochiq_savol"), DELETE()],
    "assessments:open_question_answers": lambda p: [*around(p, _open_question(p)), text("check.ochiq_savol_javoblari")],
    "assessments:plagiarism_list": _plain("plagiarism.title"),
    "assessments:plagiarism_settings": _plagiarism("check.settings"),
    "assessments:plagiarism_group": lambda p: [text("plagiarism.title", "assessments:plagiarism_list"), Step(p.shown("title"))],
    "assessments:plagiarism_pair": _plagiarism_pair,
    # statistika, reyting, yutuqlar
    "analytics:overview": _plain("numbers.statistika"),
    "analytics:behind": lambda p: [text("numbers.statistika", "analytics:overview"), text("behind.title")],
    "analytics:course_analytics": _course_part("numbers.statistika"),
    "analytics:student_stats": _student_stats,
    "analytics:student_stats_me": _student_stats,
    "gamification:leaderboard": _course_part("course.reyting"),
    "gamification:achievements": _course_part("common.yutuqlar"),
    "gamification:achievement_create": lambda p: [
        *in_course(p, p.course()), text("common.yutuqlar", "gamification:achievements", p.kwargs["slug"]), text("ach.yangi_yutuq")],
    "gamification:achievement_edit": _achievement,
    # muloqot
    "community:thread_list": _plain("common.forum"),
    "community:thread_create": lambda p: [text("common.forum", "community:thread_list"), text("talk_msg.yangi_savol_mavzu")],
    "community:thread_detail": _thread,
    "community:notifications": _plain("header.bell"),
    "community:support": _plain("support.title"),
    "community:chat_room": _chat,
    # talabaning o'zi uchun
    "study:search": _plain("search.title"),
    "study:notes": _plain("note.my_notes"),
    # hisob
    "privacy:policy": _plain("privacy.title"),
    "accounts:profile": _plain("menu.settings"),
    "telegram:settings": lambda p: [text("menu.settings", "accounts:profile"), Step("Telegram")],
    "privacy:delete_account": lambda p: [text("menu.settings", "accounts:profile"), text("erase.title")],
    "accounts:password_change": lambda p: [text("menu.settings", "accounts:profile"), text("profile.password")],
    "accounts:profile_public": _profile,
    # boshqaruv
    "accounts:admin_panel": _panel(""),
    "accounts:settings_update": _panel("accounts:settings_update"),
    "accounts:chat_routing": _panel("accounts:chat_routing"),
    "accounts:users": _panel("accounts:users"),
    "telegram:panel": _panel("telegram:panel"),
    "ops:server": _panel("ops:server"),
    "privacy:policy_edit": _panel("privacy:policy_edit"),
    "privacy:requests": _panel("privacy:requests"),
    "accounts:user_create": _with(_panel("accounts:users"), NEW),
    "accounts:user_edit": _user_edit,
    "accounts:design_center": _panel("accounts:design_center"),
    "design:course_form": _panel("design:course_form"),
    "design:course_field_edit": _panel("design:course_form"),
    "design:menu": _panel("design:menu"),
    "design:texts": _panel("design:texts"),
    "design:translations": _panel("design:translations"),
    "design:blocks": _panel("design:blocks"),
    "design:block_create": _with(_panel("design:blocks"), _word("Yangi blok")),
    "design:block_edit": _with(_panel("design:blocks"), EDIT),
    "design:public_form": lambda p: [Step(p.shown("title"))],
}

# «Orqaga» bu sahifalarga qaytarmaydi
FORMS = {
    "courses:course_create", "courses:module_create", "courses:module_edit", "courses:module_delete", "courses:topic_create", "courses:topic_edit",
    "courses:topic_delete", "courses:course_delete", "courses:competency_edit", "courses:students_close", "courses:roster_check",
    "courses:roster_add", "courses:announcement_edit",
    "assessments:quiz_delete", "assessments:assignment_delete", "assessments:open_question_delete", "assessments:question_regrade",
    "assessments:quiz_create", "assessments:quiz_edit", "assessments:quiz_take", "assessments:question_create", "assessments:question_edit",
    "assessments:question_import", "assessments:question_import_preview", "assessments:bank_question_create", "assessments:bank_import",
    "assessments:bank_import_preview", "assessments:assignment_create", "assessments:assignment_edit",
    "assessments:code_check_edit", "assessments:submission_grade", "assessments:open_question_create", "assessments:open_question_edit",
    "gamification:achievement_create", "gamification:achievement_edit", "community:thread_create", "accounts:password_change",
    "accounts:user_create", "accounts:user_edit", "design:block_create", "design:block_edit",
}


def build(context):
    """{"steps": [...], "parent": url, "form": bool} yoki None (yo'l kerak bo'lmagan sahifa: bosh sahifa, kirish, xato sahifasi)."""
    match = context["request"].resolver_match
    make = PAGES.get(match.view_name) if match else None
    if make is None:
        return None
    home = Step(tr("Bosh sahifa"), reverse("home"))
    steps = [home, *make(Page(context, match))]
    return {"steps": steps, "parent": next(s.url for s in reversed(steps[:-1]) if s.url), "form": match.view_name in FORMS}


def mark_current(items, trail, path):
    """Menyudagi qaysi band ochiq: sahifaning o'zi yoki yo'ldagi eng yaqin bo'limi."""
    places = [s.url for s in trail["steps"][1:] if s.url] if trail else []
    places.append(path)
    rank = {url: n for n, url in enumerate(places)}
    flat = [i for item in items for i in (item, *item.visible_children)]
    best = max(flat, key=lambda i: rank.get(i.href, -1), default=None)
    for item in flat:
        item.current = item is best and item.href in rank
    for item in items:
        item.current = item.current or any(c.current for c in item.visible_children)
    return items
