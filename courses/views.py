from collections import defaultdict

import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from accounts.permissions import student_required, teacher_required
from community import chat
from community.models import ChatRoom
from community.notify import notify_many
from design.course_form import display_items
from design.texts import get_text, lazy_text
from gamification import services as gamification

from . import catalog, tasks
from .access import CourseState, only_visible, teachers_of, trial_open, visible_enrollments
from .forms import CompetencyForm, ModuleForm, ReviewForm, TopicForm
from .manage import auto_order, back, get_managed as _manage, opening_text, structure_url
from .models import Certificate, Competency, Course, CourseReview, Enrollment, Module, Topic, TopicOpening, TopicProgress
from assessments import answers as student_answers
from assessments.models import Assignment, Attempt, OpenAnswer, Quiz, Submission, extended_dues
from .points import course_points, topic_items, topic_points
from .services import build_outline, course_progress, next_step, notify_module_unlocked, touch, try_complete


# ------------------------------------------------------------------ Kurslar
def course_detail(request, slug):
    course = get_object_or_404(Course.objects.select_related("teacher", "trial_topic"), slug=slug)
    user = request.user
    if not user.is_authenticated:
        return catalog.public_course(request, course)
    if not course.is_published and not course.can_manage(user):
        raise PermissionDenied
    state = CourseState(user, course)
    ctx = {
        "course": course, "state": state, "outline": build_outline(state), "manage": course.can_manage(user),
        "pretest": state.pretest, "final_quiz": state.final_quiz, "final_project": state.final_assignment, "today": timezone.localdate(),
        "share": catalog.share_tags(request, course), "trial": course.open_trial,
        "extra_items": display_items(course), "final_sub": None, "final_access": None, "final_quiz_best": None, "final_quiz_passed": False, "can_review": False,
    }
    if user.is_student and state.enrolled:
        done, total, percent = course_progress(user, course)
        ctx.update(progress={"done": done, "total": total, "percent": percent}, points=course_points(course, user).get(user.pk, 0),
                   has_points=bool(with_items := topic_items(course)),
                   certificate=Certificate.objects.filter(enrollment=state.enrollment).first(), **review_context(state.enrollment))
        mine = topic_points(course, user).get(user.pk, {})
        for row in ctx["outline"]:
            for t in row["topics"]:
                t["points"] = mine.get(t["topic"].pk, 0) if t["topic"].pk in with_items else None
        if state.pretest:
            ctx["pretest_attempt"] = state.pretest.attempts.filter(student=user).first()
        if state.final_quiz or state.final_assignment:
            ctx["final_access"] = state.final_access()
        if state.final_quiz:
            att = list(state.final_quiz.attempts.filter(student=user))
            ctx["final_quiz_best"] = max((a.score for a in att), default=None)
            ctx["final_quiz_passed"] = state.final_quiz.id in state.passed_quizzes
        if state.final_assignment:
            ctx["final_sub"] = state.final_assignment.submissions.filter(student=user).first()
    if ctx["manage"] or not state.staff:
        ctx["achievements"] = gamification.course_view(course, None if state.staff else user)
    if ctx["manage"]:
        ctx["student_count"] = visible_enrollments(user).filter(course=course).count()
        ctx["pending_count"] = only_visible(Submission.objects.filter(assignment__course=course, status="submitted"), user, "assignment__course").values("assignment").distinct().count()
        ctx["responders"] = chat.responders(course)
    if chat.chat_enabled():
        ctx["can_ask"] = user.is_student and state.enrolled
        if ctx["can_ask"]:
            room = ChatRoom.objects.filter(kind=ChatRoom.Kind.COURSE, course=course, student=user).first()
            ctx["ask_unread"] = chat.room_unread(user, room) if room else 0
        elif tasks.can_answer(user, course):
            ctx["rooms"] = chat.course_rooms(course, user)
    return render(request, "courses/course_detail.html", ctx)


@student_required
@require_POST
def enroll(request, slug):
    course = get_object_or_404(Course, slug=slug, is_published=True)
    if course.end_date and timezone.localdate() > course.end_date:
        messages.warning(request, get_text("course_msg.bu_kurs_tugagan_yozilib_bolmaydi"))
        return redirect(course)
    row, created = Enrollment.objects.get_or_create(course=course, student=request.user)
    if row.access == Enrollment.Access.BLOCKED:
        messages.warning(request, get_text("closed.blocked"))
        return redirect(course)
    if not row.is_open:                       # chiqarilgan talaba qayta yozildi: avvalgi natijalari o'z joyida
        row.set_access(Enrollment.Access.OPEN)
        created = True
    if created:
        notify_many(teachers_of(course, request.user), lazy_text("notice.kursiga_yozildi", ism=request.user.display_name, kurs=course.title), course.get_absolute_url())
        messages.success(request, get_text("course_msg.kursga_yozildingiz_avval_kirish_testini") if course.pretest else get_text("course_msg.kursga_yozildingiz"))
    return redirect("courses:learn", slug=course.slug)


@login_required
def learn(request, slug):
    """Kursga kirish: talabani chap menyuli o'qish sahifasiga, to'xtagan joyiga olib boradi."""
    course = get_object_or_404(Course, slug=slug)
    if not request.user.is_student:
        return redirect(course)
    if not course.is_published:
        raise PermissionDenied
    state = CourseState(request.user, course)
    # Oxirgi ishidan keyin kursda ochilmagan mavzu qolgan, keyin u o'chirilgan bo'lishi mumkin: kurs shu yerda yakunlanadi
    if state.can_act and not (state.final_quiz or state.final_assignment) and state.all_modules_passed() and try_complete(state.enrollment):
        return redirect(course)
    return redirect(next_step(state) or course)


# ------------------------------------------------------------------ Modul
@teacher_required
def module_create(request, slug):
    course = _manage(request, get_object_or_404(Course, slug=slug))
    form = ModuleForm(request.POST or None, course=course, initial={"start_date": course.start_date, "end_date": course.end_date})
    if request.method == "POST" and form.is_valid():
        module = form.save(commit=False)
        module.course = course
        auto_order(course.modules, module)
        module.save()
        messages.success(request, get_text("course_msg.modul_qoshildi"))
        return back(request, course)
    return render(request, "form_page.html", {"form": form, "title": get_text("course_msg.yangi_modul", kurs=course.title)})


@teacher_required
def module_edit(request, pk):
    module = get_object_or_404(Module.objects.select_related("course"), pk=pk)
    _manage(request, module.course)
    form = ModuleForm(request.POST or None, instance=module, course=module.course)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, get_text("course_msg.modul_yangilandi"))
        return back(request, module.course)
    return render(request, "form_page.html", {"form": form, "title": get_text("course_msg.tahrirlash", modul=module.title)})


# ------------------------------------------------------------------ Mavzu
@teacher_required
def topic_create(request, pk):
    module = get_object_or_404(Module.objects.select_related("course"), pk=pk)
    course = _manage(request, module.course)
    form = TopicForm(request.POST or None, request.FILES or None, instance=Topic(module=module, publish_at=None, announced=False))
    if request.method == "POST" and form.is_valid():
        topic = form.save(commit=False)
        auto_order(module.topics, topic)
        topic.save()
        form.save_files()
        form.save_opening()
        messages.success(request, get_text("course_msg.mavzu_qoshildi") if topic.is_open else opening_text(topic))
        return back(request, structure_url(course))
    return render(request, "form_page.html", {"form": form, "title": get_text("course_msg.yangi_mavzu", modul=module.title), "multipart": True})


@teacher_required
def topic_edit(request, pk):
    topic = get_object_or_404(Topic.objects.select_related("module__course"), pk=pk)
    _manage(request, topic.module.course)
    form = TopicForm(request.POST or None, request.FILES or None, instance=topic)
    if request.method == "POST" and form.is_valid():
        form.save()
        form.save_files()
        form.save_opening()
        messages.success(request, get_text("course_msg.mavzu_yangilandi"))
        return back(request, topic)
    return render(request, "form_page.html", {"form": form, "title": get_text("course_msg.tahrirlash_2", mavzu=topic.title), "multipart": True})


def _topic_items(state, topic, user):
    """Mavzu ichidagi test / topshiriq / ochiq savollar va talabaning har biri bo'yicha bahosi."""
    items = []
    attempts = {}
    for at in Attempt.objects.filter(student=user, quiz__topic=topic).order_by("submitted_at"):
        attempts.setdefault(at.quiz_id, []).append(at)
    for q in topic.quizzes.all():
        at = attempts.get(q.id, [])
        best = max((a.score for a in at), default=None)
        passed = q.id in state.passed_quizzes
        items.append({"kind": "quiz", "label": get_text("common.test_2"), "obj": q, "title": q.title, "url": q.get_absolute_url(), "required": q.required,
                      "score": best, "max": q.max_score, "need": q.pass_score, "passed": passed,
                      "status": "passed" if passed else ("failed" if at else "new"), "note": get_text("course_msg.urinish", soni=len(at)) if at else ""})
    subs = {}
    for sb in Submission.objects.filter(student=user, assignment__topic=topic).order_by("submitted_at"):
        subs[sb.assignment_id] = sb
    extended = extended_dues(student=user, assignment__topic=topic)
    for a in topic.assignments.prefetch_related("criteria"):
        sb = subs.get(a.id)
        passed = a.id in state.passed_assignments
        status = "passed" if passed else ("pending" if sb and sb.status == "submitted" else ("failed" if sb else "new"))
        items.append({"kind": "assignment", "label": get_text("common.topshiriq_2"), "obj": a, "title": a.title, "url": a.get_absolute_url(), "required": a.required,
                      "score": sb.total_score if sb and sb.status == "graded" else None, "max": a.max_score, "need": a.pass_score,
                      "passed": passed, "status": status, "note": "", "work": sb, "due": a.due_at(user, extended),
                      "feedback": sb.teacher_comment if sb and sb.status == "graded" else ""})
    answers = {oa.question_id: oa for oa in OpenAnswer.objects.filter(student=user, question__topic=topic)}
    for oq in topic.open_questions.all():
        oa = answers.get(oq.id)
        passed = oq.id in state.passed_questions
        status = "passed" if passed else ("pending" if oa and oa.status == "submitted" else ("failed" if oa else "new"))
        items.append({"kind": "question", "label": get_text("common.savol_2"), "obj": oq, "title": None, "url": "", "required": oq.required,
                      "score": oa.score if oa and oa.status == "graded" else None, "max": oq.max_score, "need": oq.pass_score,
                      "passed": passed, "status": status, "answer": oa, "feedback": oa.feedback if oa else "", "note": ""})
    for it in items:
        if it["kind"] != "quiz":
            work = it["work"] if it["kind"] == "assignment" else it["answer"]
            it["box"] = student_answers.box(it["kind"], it["obj"], work, open_=state.can_act, passed=it["passed"])
    return items


def _neighbours(state, topic, done):
    """Oldingi va keyingi sahifa, modul chegarasidan ham o'tadi. Modul oxirida talabaga keyingi ishi (masalan, modul testi) taklif qilinadi."""
    topics = [t for m in state.modules for t in m.topics.all()]
    idx = next(i for i, t in enumerate(topics) if t.id == topic.id)
    prev, after = topics[idx - 1] if idx else None, topics[idx + 1] if idx + 1 < len(topics) else None
    if not state.staff and done and not state.read_only and (after is None or after.module_id != topic.module_id):
        step = next_step(state)
        after = step if step != topic else None
    return prev, after


def topic_detail(request, pk):
    topic = get_object_or_404(Topic.objects.select_related("module__course__teacher"), pk=pk)
    course, user = topic.module.course, request.user
    if not user.is_authenticated:
        return catalog.trial_lesson(request, topic) if trial_open(topic) else redirect_to_login(request.get_full_path())
    if not course.is_published and not course.can_manage(user):
        raise PermissionDenied
    state = CourseState(user, course)
    acc = state.topic_access(topic)
    if not acc:
        if trial_open(topic):
            return catalog.trial_lesson(request, topic, state=state, reason=acc.reason)
        messages.warning(request, acc.reason)
        return redirect(course)
    done = topic.id in state.done_topics
    prev_topic, next_topic = _neighbours(state, topic, done)
    manage = course.can_manage(user)
    ctx = {
        "topic": topic, "files": topic.files.all(), "course": course, "module": topic.module, "done": done,
        "prev_topic": prev_topic, "next_topic": next_topic,
        "read_only": state.read_only, "now": timezone.now(), "manage": manage, "can_complete": False, "blocked_by_items": False, "state": state,
    }
    if user.is_student:
        if state.enrolled and not state.read_only:
            touch(user, course)
            TopicOpening.objects.get_or_create(student=user, topic=topic)       # topshiriq muddati shu paytdan boshlanadi
        items = _topic_items(state, topic, user)
        ctx["items"] = tasks.decorate(items, user, topic)
        ctx["topic_points"] = topic_points(course, user).get(user.pk, {}).get(topic.pk, 0)
        ctx["points"] = course_points(course, user).get(user.pk, 0)
        ctx["chat_on"] = state.enrolled and chat.chat_enabled()
        ctx["items_ok"] = state.topic_items_done(topic)
        ctx["can_complete"] = state.can_act and not done and ctx["items_ok"]
        ctx["blocked_by_items"] = state.can_act and not done and not ctx["items_ok"]
        scored = [i for i in items if i["score"] is not None]
        ctx["grades"] = scored
        if state.enrolled and chat.chat_enabled():
            ctx["chat_room"] = chat.course_room(course, user)
            ctx["responders"] = chat.responders(course, user)
            ctx["responders_label"] = get_text("talk.javob_beruvchilar") + ": " + ", ".join(r.display_name for r in ctx["responders"])
    elif manage:
        ctx["quizzes"] = topic.quizzes.all()
        ctx["assignments"] = topic.assignments.all()
        ctx["open_questions"] = topic.open_questions.all()
    if user.can_teach and tasks.can_answer(user, course):
        ctx["rooms"] = chat.course_rooms(course, user)
    return render(request, "courses/topic_detail.html", ctx)


@student_required
@require_POST
def topic_complete(request, pk):
    topic = get_object_or_404(Topic.objects.select_related("module__course"), pk=pk)
    course, user = topic.module.course, request.user
    state = CourseState(user, course)
    acc = state.topic_access(topic)
    if not acc or not state.can_act:
        messages.warning(request, acc.reason or get_text("course_msg.kurs_yakunlangan_faqat_korish_rejimi"))
        return redirect(course)
    if state.progressive and not state.topic_items_done(topic):
        messages.warning(request, get_text("course_msg.mavzuni_tugatish_uchun_avval_majburiy"))
        return redirect(topic)
    _, created = TopicProgress.objects.get_or_create(student=user, topic=topic)
    if created:
        touch(user, course)
        gamification.after_topic_complete(user, topic)
        notify_module_unlocked(user, course, topic.module)
        enrollment = Enrollment.objects.current().filter(course=course, student=user).first()
        if enrollment:
            try_complete(enrollment)
        messages.success(request, get_text("course_msg.mavzu_tugatildi"))
    topics = list(topic.module.topics.live())
    idx = next(i for i, t in enumerate(topics) if t.id == topic.id)
    if idx + 1 < len(topics):
        return redirect(topics[idx + 1])
    state = CourseState(user, course)
    step = None if state.read_only else next_step(state)      # modul tugadi: modul testi yoki keyingi modulning birinchi mavzusi
    return redirect(step if step and step != topic else course)


# ------------------------------------------------------------------ Kompetensiyalar
def _competencies_page(request, course, form, editing=None, edit_form=None):
    return render(request, "courses/competencies.html", {
        "course": course, "items": course.competencies.annotate(n=Count("questions")).order_by("id"), "form": form,
        "editing": editing, "edit_form": edit_form,
    })


@teacher_required
def competencies(request, slug):
    course = _manage(request, get_object_or_404(Course, slug=slug))
    form = CompetencyForm(request.POST or None, course=course)
    if request.method == "POST" and form.is_valid():
        try:
            Competency.objects.create(course=course, name=form.cleaned_data["name"])
            messages.success(request, get_text("course_msg.kompetensiya_qoshildi"))
        except IntegrityError:
            messages.warning(request, get_text("course_msg.bunday_kompetensiya_allaqachon_bor"))
        return redirect("courses:competencies", slug=course.slug)
    return _competencies_page(request, course, form)


@teacher_required
def competency_edit(request, pk):
    """Nomni ro'yxatning o'zida tahrirlash; savollar bog'lanishi o'zgarmaydi."""
    comp = get_object_or_404(Competency.objects.select_related("course"), pk=pk)
    course = _manage(request, comp.course)
    form = CompetencyForm(request.POST or None, instance=comp, course=course, auto_id="edit_%s")
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, get_text("course_msg.kompetensiya_yangilandi"))
        return redirect("courses:competencies", slug=course.slug)
    return _competencies_page(request, course, CompetencyForm(course=course), editing=comp.pk, edit_form=form)


@teacher_required
@require_POST
def competency_delete(request, pk):
    comp = get_object_or_404(Competency.objects.select_related("course"), pk=pk)
    _manage(request, comp.course)
    comp.delete()
    return redirect("courses:competencies", slug=comp.course.slug)


# ------------------------------------------------------------------ Talabalarim, sertifikat
@teacher_required
def my_students(request):
    enrollments = visible_enrollments(request.user).filter(course__in=Course.objects.managed_by(request.user)).select_related("student", "course", "group")
    enrollments = list(enrollments.order_by("course__title", "student__last_name"))
    course_ids = {e.course_id for e in enrollments}
    totals = {r["module__course"]: r["n"] for r in Topic.objects.live().filter(module__course__in=course_ids).values("module__course").annotate(n=Count("id"))}
    done = defaultdict(int)
    for r in TopicProgress.objects.filter(topic__module__course__in=course_ids).values("student", "topic__module__course").annotate(n=Count("id")):
        done[(r["student"], r["topic__module__course"])] = r["n"]
    points = {c.pk: course_points(c) for c in {e.course for e in enrollments}}
    rows = []
    for e in enrollments:
        total = totals.get(e.course_id, 0)
        d = done.get((e.student_id, e.course_id), 0)
        rows.append({"e": e, "percent": round(d / total * 100) if total else 0,
                     "points": points[e.course_id].get(e.student_id, 0)})
    return render(request, "courses/my_students.html", {"rows": rows})


def certificate(request, code):
    """Ochiq sahifa: sertifikatni ko'rish, chop etish va haqiqiyligini tekshirish."""
    cert = get_object_or_404(Certificate.objects.select_related("enrollment__student", "enrollment__course__teacher"), code=code.upper())
    enrollment = cert.enrollment
    url = request.build_absolute_uri(cert.get_absolute_url())
    own = request.user.is_authenticated and enrollment.student_id == request.user.pk
    return render(request, "courses/certificate.html", {
        "cert": cert, "enrollment": enrollment, "course": enrollment.course, "url": url, "own": own,
        # SVG: chop etilganda ham tiniq; o'lchamini shablondagi CSS beradi
        "qr": mark_safe(segno.make(url, error="m", micro=False).svg_inline(border=2, omitsize=True, dark="#1f2937", light="#fff")),
        **(review_context(enrollment) if own else {"can_review": False}),
    })


# ------------------------------------------------------------------ Kurs haqida fikr
def can_review(enrollment):
    return enrollment.is_open and enrollment.status == Enrollment.Status.COMPLETED


def review_context(enrollment):
    return {"can_review": can_review(enrollment), "review": CourseReview.objects.filter(enrollment=enrollment).first(), "review_max": CourseReview.MAX_COMMENT}


@student_required
@require_POST
def review(request, slug):
    """Kursni yakunlagan talabaning bahosi va fikri; keyin o'zgartirsa ham bo'ladi."""
    course = get_object_or_404(Course, slug=slug)
    enrollment = get_object_or_404(Enrollment.objects.current(), course=course, student=request.user)
    form = ReviewForm(request.POST)
    if not can_review(enrollment):
        messages.warning(request, get_text("review_course.faqat_yakunlagan"))
    elif not form.is_valid():
        messages.warning(request, get_text("review_course.xato", chegara=CourseReview.MAX_COMMENT))
    else:
        _, created = CourseReview.objects.update_or_create(enrollment=enrollment, defaults=form.cleaned_data)
        if created:
            notify_many(teachers_of(course, request.user), lazy_text("notice.kurs_haqida_fikr", ism=request.user.display_name, kurs=course.title, baho=form.cleaned_data["rating"]),
                        reverse("analytics:course_analytics", args=[course.slug]) + "?bolim=fikrlar")
        messages.success(request, get_text("review_course.rahmat"))
    return redirect(course)
