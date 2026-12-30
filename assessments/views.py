import hashlib
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.permissions import student_required, teacher_required
from community.chat import chat_enabled
from community.notify import notify
from courses.access import CourseState, can_grade, only_visible, visible_enrollments
from courses.manage import delete_to_trash
from courses.models import Course, Module, Topic
from courses.services import next_step, touch
from courses.tasks import student_chat
from design.bilingual import lazy_field
from design.texts import get_text, lazy_text, tr, word
from gamification import services as gamification
from ops.files import attachment_response

from . import answers, autocheck, bank, codeutils, plagiarism, practice, regrade, sessions
from .code_review import code_context
from .forms import (
    AnswerForm, AssignmentForm, ChoiceFormSet, CriteriaFormSet, DrawForm, GradeForm, OpenGradeForm, OpenQuestionForm, QuestionForm,
    QuizForm, ReviewCommentForm, SubmissionForm,
)
from .github import fetch_snapshot, parse_repo
from .models import (
    AnswerFile, Assignment, Attempt, OpenAnswer, OpenQuestion, Question, Quiz, ReviewComment, Submission,
)
from .services import grade_open_answer, grade_submission, process_submission


def _manage_course(request, course):
    if not course.can_manage(request.user):
        raise PermissionDenied
    return course


def _grade_student(request, course, student):
    if not can_grade(request.user, course, student):
        raise PermissionDenied


def _scan_if_enabled(request, form, item):
    """Plagiat tekshiruvi hozir yoqilgan bo'lsa, yuborib bo'lingan ishlar ham solishtiriladi."""
    if item.check_plagiarism and "check_plagiarism" in form.changed_data and (found := plagiarism.scan(item)):
        messages.warning(request, get_text("check.scan_found", soni=found, n=found))


def _auto_order(qs, obj):
    if not obj.order:
        obj.order = (qs.aggregate(m=Max("order"))["m"] or 0) + 1


# =============================================================== TESTLAR (boshqaruv)
@teacher_required
def quiz_create(request, slug):
    """?tur=pretest|final|module|topic  &modul=<id> (modul testi)  &mavzu=<id> (mavzu testi)"""
    course = _manage_course(request, get_object_or_404(Course, slug=slug))
    kind = request.GET.get("tur") or ("pretest" if request.GET.get("pretest") else "module")
    if kind not in Quiz.Kind.values:
        kind = Quiz.Kind.MODULE
    module = topic = None
    if kind == Quiz.Kind.MODULE:
        module = get_object_or_404(Module, pk=request.GET.get("modul"), course=course)
    elif kind == Quiz.Kind.TOPIC:
        topic = get_object_or_404(Topic, pk=request.GET.get("mavzu"), module__course=course)
    form = QuizForm(request.POST or None, course=course, kind=kind, module=module, topic=topic)
    if request.method == "POST" and form.is_valid():
        quiz = form.save()
        _auto_order(course.quizzes, quiz)
        quiz.save()
        messages.success(request, get_text("quiz_msg.test_yaratildi_endi_savollar_qoshing"))
        return redirect(quiz)
    label = word(dict(Quiz.Kind.choices)[kind])
    return render(request, "form_page.html", {"form": form, "title": get_text("quiz_msg.yangi", tur=label), "subtitle": course.title})


@teacher_required
def quiz_edit(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course"), pk=pk)
    _manage_course(request, quiz.course)
    form = QuizForm(request.POST or None, instance=quiz, course=quiz.course)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, get_text("quiz_msg.test_yangilandi"))
        return redirect(quiz)
    return render(request, "form_page.html", {"form": form, "title": get_text("quiz_msg.tahrirlash", test=quiz.title)})


@teacher_required
def quiz_delete(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course", "topic"), pk=pk)
    return delete_to_trash(request, quiz, quiz.course, get_text("common.test_2"), "quiz", quiz.topic or quiz.course)


def _question_view(request, home, question=None):
    """Savol muharriri. home — savol turadigan joy: test (Quiz) yoki kurs banki (Course)."""
    quiz = home if isinstance(home, Quiz) else None
    course = quiz.course if quiz else home
    home_url = quiz.get_absolute_url() if quiz else reverse("assessments:bank", args=[course.slug])
    # bankda ketma-ket savol qo'shilayotganda mavzu, kompetensiya va qiyinlik avvalgisidek turadi
    initial = {name: request.GET[name] for name in ("topic", "competency", "difficulty") if request.GET.get(name)}
    form = QuestionForm(request.POST or None, instance=question, course=course, in_bank=quiz is None, initial=initial)
    kind = request.POST.get("kind", "") or (question.kind if question else Question.Kind.SINGLE)
    formset = ChoiceFormSet(request.POST or None, instance=question or Question(), kind=kind)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        if form.cleaned_data["kind"] == Question.Kind.SINGLE and formset.correct_count() != 1:
            form.add_error("kind", get_text("quiz_msg.bitta_togri_javob_turida_aynan"))
        else:
            before, pairs = (regrade.verdicts(question), regrade.pair_texts(question)) if question else (None, {})
            with transaction.atomic():
                q = form.save(commit=False)
                q.quiz, q.bank = quiz, None if quiz else course
                _auto_order(quiz.questions if quiz else course.bank_questions, q)
                q.save()
                formset.instance = q
                formset.save()
                regrade.follow_pairs(q, pairs)
            messages.success(request, get_text("quiz_msg.savol_saqlandi"))
            if question and regrade.verdicts(q) != before and regrade.stale(q):          # yuborib bo'lingan testlar eski kalit bilan baholangan
                return redirect("assessments:question_regrade", pk=q.pk)
            if "yana" not in request.POST:
                return redirect(home_url)
            if quiz:
                return redirect("assessments:question_create", pk=quiz.pk)
            kept = urlencode({"topic": q.topic_id or "", "competency": q.competency_id or "", "difficulty": q.difficulty})
            return redirect(f"{reverse('assessments:bank_question_create', args=[course.slug])}?{kept}")
    return render(request, "assessments/question_form.html", {
        "form": form, "formset": formset, "home_url": home_url, "home_title": quiz.title if quiz else tr("Savollar banki"), "course": course,
        "is_new": question is None, "stale": len(regrade.stale(question)) if question and request.method == "GET" else 0, "question": question,
        "title": get_text("quiz_msg.savolni_tahrirlash") if question else get_text("quiz_msg.yangi_savol"),
    })


@teacher_required
def question_create(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course"), pk=pk)
    _manage_course(request, quiz.course)
    return _question_view(request, quiz)


@teacher_required
def question_edit(request, pk):
    question = get_object_or_404(Question.objects.select_related("quiz__course", "bank"), pk=pk, quiz__trash__isnull=True)
    _manage_course(request, question.course)
    return _question_view(request, question.quiz or question.bank, question)


@teacher_required
def question_regrade(request, pk):
    """Javob kaliti tuzatildi: kimning bali qanday o'zgarishi ko'rsatiladi va tasdiqlansa qayta hisoblanadi."""
    question = get_object_or_404(Question.objects.select_related("quiz__course", "bank"), pk=pk, quiz__trash__isnull=True)
    course = _manage_course(request, question.course)
    home = question.quiz or reverse("assessments:bank", args=[course.slug])
    if request.method == "POST":
        moved = regrade.apply(question, request.user)
        messages.success(request, get_text("regrade.tayyor", soni=len(moved), n=len(moved)) if moved else get_text("regrade.ball_ozgarmadi"))
        return redirect(home)
    found = regrade.preview(question)
    if not found["attempts"]:
        return redirect(home)
    rows = found["rows"]
    # boshqa guruh talabalarining ismi ko'rinmaydi, lekin kalit hamma uchun bitta: soni to'liq aytiladi
    seen = set(visible_enrollments(request.user, include_closed=True).filter(course=course).values_list("student", flat=True))
    return render(request, "assessments/regrade.html", {
        "question": question, "course": course, "count": len(rows), "attempts": found["attempts"], "rows": [r for r in rows if r["student"].pk in seen],
        "ups": sum(r["up"] for r in rows), "home_url": question.quiz.get_absolute_url() if question.quiz_id else home})


@teacher_required
@require_POST
def question_delete(request, pk):
    question = get_object_or_404(Question.objects.select_related("quiz__course"), pk=pk, quiz__isnull=False, quiz__trash__isnull=True)
    _manage_course(request, question.quiz.course)
    quiz = question.quiz
    question.delete()
    messages.info(request, get_text("quiz_msg.savol_ochirildi"))
    return redirect(quiz)


# =============================================================== TESTLAR (talaba)
@login_required
def quiz_detail(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course", "module", "topic"), pk=pk)
    course, user = quiz.course, request.user
    if user.can_teach:
        _manage_course(request, course)
        questions = quiz.questions.prefetch_related("choices").select_related("competency")
        return render(request, "assessments/quiz_detail.html", {
            "quiz": quiz, "course": course, "questions": questions, "manage": True, "allowed": quiz.max_attempts, "draw": bank.summary(quiz),
            "draw_form": DrawForm(course=course, quiz=quiz), "bank_size": bank.questions(course).count(),
        })

    state = CourseState(user, course)
    acc = state.quiz_access(quiz)
    if not acc:
        messages.warning(request, acc.reason)
        return redirect(course)
    attempts = list(quiz.attempts.filter(student=user).select_related("student"))
    allowed = quiz.attempts_allowed(user)
    left = max(0, allowed - len(attempts)) if allowed else None
    session = sessions.current(quiz, user) if state.can_act else None
    return render(request, "assessments/quiz_detail.html", {
        "quiz": quiz, "course": course, "attempts": attempts, "left": left, "allowed": allowed, "state": state, "manage": False,
        "session": session, "answered": sum(1 for x in session.answers.values() if x) if session else 0,
        "minutes_left": -(-sessions.seconds_left(session) // 60) if session and session.ends_at else None,
        "can_take": state.can_act and (left is None or left > 0) and bank.has_questions(quiz),
        "mistakes": practice.summary(practice.mistakes(user, course))["left"] if practice.answers_open(quiz, attempts) else 0,
    })


@never_cache
@student_required
def quiz_take(request, pk):
    """Boshlash (POST start), davom ettirish (GET) va yuborish (POST session). Test serverda boshlanadi: assessments/sessions.py."""
    quiz = get_object_or_404(Quiz.objects.select_related("course", "module", "topic"), pk=pk)
    course, user = quiz.course, request.user
    session = sessions.current(quiz, user)
    ran_out = session is not None and sessions.is_over(session)
    state = CourseState(user, course)       # vaqti tugagan testni baholab yopadi
    acc = state.quiz_access(quiz)
    if not acc:
        messages.warning(request, acc.reason)
        return redirect(course)
    if ran_out:
        return _time_is_up(request, quiz)
    if not state.can_act:
        messages.warning(request, get_text("quiz_msg.kurs_yakunlangan_testlarni_faqat_korish"))
        return redirect(quiz)

    if request.method == "POST" and "start" in request.POST:
        used = quiz.attempts.filter(student=user).count()
        if session is None and quiz.max_attempts and used >= quiz.attempts_allowed(user):
            messages.warning(request, get_text("quiz.urinishlar_tugagan"))
            return redirect(quiz)
        if sessions.start(quiz, user) is None:
            messages.warning(request, get_text("quiz.bu_testda_hali_savollar_yoq"))
            return redirect(quiz)
        touch(user, course)
        return redirect("assessments:quiz_take", pk=quiz.pk)

    if request.method == "POST":
        if session and str(session.pk) == request.POST.get("session"):
            attempt = sessions.finish(session.pk, request.POST)
            if attempt:
                return redirect(attempt)
        # ikki marta bosilgan yoki boshqa oynada yuborilgan: oxirgi natija ko'rsatiladi
        last = quiz.attempts.filter(student=user).first()
        return redirect(last if last and not session else quiz)

    if session is None:
        return redirect(quiz)
    questions = sessions.questions_of(session)
    if not questions:
        session.delete()
        messages.warning(request, get_text("quiz.bu_testda_hali_savollar_yoq"))
        return redirect(quiz)
    return render(request, "assessments/quiz_take.html", {
        "quiz": quiz, "questions": questions, "session": session, "seconds_left": sessions.seconds_left(session), "course": course,
    })


def _time_is_up(request, quiz):
    messages.warning(request, get_text("quiz_msg.vaqt_tugadi_saqlanganlar_baholandi"))
    return redirect(quiz.attempts.filter(student=request.user).first() or quiz)


@student_required
@require_POST
def quiz_save(request, pk):
    """Belgilangan javobni darhol saqlaydi. Test yopilgan bo'lsa 409: sahifa natijaga o'tadi."""
    number = lambda name: int(value) if (value := request.POST.get(name, "")).isdecimal() else 0
    session = sessions.save_answer(number("session"), request.user, number("question"), request.POST.getlist("choice"))
    if session is None or session.quiz_id != pk:
        return JsonResponse({"closed": True}, status=409)
    return JsonResponse({"left": sessions.seconds_left(session)})


@login_required
def attempt_result(request, pk):
    attempt = get_object_or_404(Attempt.objects.select_related("quiz__course", "student"), pk=pk)
    quiz, user = attempt.quiz, request.user
    manager = can_grade(user, quiz.course, attempt.student)
    if attempt.student_id != user.id and not manager:
        raise PermissionDenied
    attempts = list(quiz.attempts.filter(student=attempt.student).select_related("student"))
    exhausted = bool(quiz.max_attempts) and len(attempts) >= quiz.attempts_allowed(attempt.student)
    is_pretest = quiz.kind == Quiz.Kind.PRETEST
    opened = practice.answers_open(quiz, attempts)
    reveal = manager or opened
    step = None
    if attempt.student_id == user.id and (is_pretest or attempt.passed):         # natijadan to'g'ri keyingi ishga
        state = CourseState(user, quiz.course)
        step = quiz.topic if quiz.topic_id and quiz.topic_id not in state.done_topics else None if state.read_only else next_step(state)
    found = attempt.answers.select_related("question__competency").prefetch_related("question__choices").order_by("id")
    return render(request, "assessments/attempt_result.html", {
        "attempt": attempt, "quiz": quiz, "answers": found, "reveal": reveal, "show_marks": not is_pretest or manager,
        "exhausted": exhausted, "course": quiz.course, "step": step,
        "again": attempt.student_id == user.id and not (is_pretest or attempt.passed or exhausted),
        "mistakes": practice.summary(practice.mistakes(user, quiz.course))["left"] if opened and not manager else 0,
    })


# =============================================================== TOPSHIRIQLAR (boshqaruv)
def _assignment_view(request, course, assignment=None, kind=None, module=None, topic=None):
    form = AssignmentForm(request.POST or None, request.FILES or None, instance=assignment, kind=kind)
    formset = CriteriaFormSet(request.POST or None, instance=assignment or Assignment())
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            obj = form.save(commit=False)
            obj.course = course
            if assignment is None:
                obj.kind, obj.module, obj.topic = kind, module, topic
                if kind == Assignment.Kind.FINAL:
                    obj.required = True
            obj.save()
            formset.instance = obj
            formset.save()
            obj.recalc_max_score()
            form.save_key_files()
        messages.success(request, get_text("quiz_msg.topshiriq_saqlandi"))
        _scan_if_enabled(request, form, obj)
        return redirect(obj)
    label = word(dict(Assignment.Kind.choices).get(kind or (assignment.kind if assignment else ""), get_text("common.topshiriq_2")))
    return render(request, "assessments/assignment_form.html", {
        "form": form, "formset": formset, "course": course, "title": get_text("quiz_msg.topshiriqni_tahrirlash") if assignment else get_text("quiz_msg.yangi", tur=label),
    })


@teacher_required
def assignment_create(request, slug):
    """?tur=final|module|topic  &modul=<id>  &mavzu=<id>   (eski ?final=1 ham ishlaydi)"""
    course = _manage_course(request, get_object_or_404(Course, slug=slug))
    kind = request.GET.get("tur") or ("final" if request.GET.get("final") == "1" else "topic" if request.GET.get("mavzu") else "module")
    if kind == Assignment.Kind.FINAL:
        existing = course.final_assignment
        if existing:
            messages.info(request, get_text("quiz_msg.bu_kursda_yakuniy_loyiha_allaqachon"))
            return redirect(existing)
        return _assignment_view(request, course, kind=kind)
    if kind == Assignment.Kind.TOPIC:
        topic = get_object_or_404(Topic, pk=request.GET.get("mavzu"), module__course=course)
        return _assignment_view(request, course, kind=kind, topic=topic)
    module = get_object_or_404(Module, pk=request.GET.get("modul"), course=course)
    return _assignment_view(request, course, kind=Assignment.Kind.MODULE, module=module)


@teacher_required
def assignment_edit(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related("course"), pk=pk)
    _manage_course(request, assignment.course)
    return _assignment_view(request, assignment.course, assignment=assignment)


@teacher_required
def assignment_delete(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related("course", "topic"), pk=pk)
    return delete_to_trash(request, assignment, assignment.course, get_text("common.topshiriq_2"), "assignment", assignment.topic or assignment.course)


# =============================================================== TOPSHIRIQLAR (talaba)
def _create_submission(request, assignment, form):
    sub = form.save(commit=False)
    sub.assignment, sub.student = assignment, request.user
    due = assignment.due_at(request.user)
    sub.is_late = bool(due and timezone.now() > due)
    if sub.method == Submission.Method.ZIP:
        f = form.cleaned_data["zip_file"]
        sub.zip_size, sub.zip_sha256 = f.size, codeutils.sha256_of(f)
    else:
        data, error = fetch_snapshot(sub.github_url)
        if data:
            repo = parse_repo(sub.github_url)[1]
            sub.zip_file.save(f"{repo}.zip", ContentFile(data), save=False)
            sub.zip_size, sub.zip_sha256 = len(data), hashlib.sha256(data).hexdigest()
        else:
            sub.snapshot_error = error
    sub.save()
    touch(request.user, assignment.course)
    process_submission(sub)
    return sub


@login_required
def assignment_detail(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related("course", "module", "topic"), pk=pk)
    course, user = assignment.course, request.user
    criteria = assignment.criteria.all()

    if user.can_teach:
        _manage_course(request, course)
        subs = only_visible(assignment.submissions, user, "assignment__course").select_related("student").order_by("-submitted_at")
        latest = {}
        for s in subs:
            latest.setdefault(s.student_id, s)
        return render(request, "assessments/assignment_detail.html", {
            "assignment": assignment, "course": course, "criteria": criteria, "due": None, "manage": True,
            "latest": list(latest.values()), "open_flags": len(plagiarism.group_flags(plagiarism.flags_for(user).filter(assignment=assignment, status="open"))),
        })

    state = CourseState(user, course)
    acc = state.assignment_access(assignment)
    if not acc:
        messages.warning(request, acc.reason)
        return redirect(course)
    if request.method == "GET" and assignment.topic_id and state.enrolled:      # mavzu topshirig'i dars sahifasining o'zida topshiriladi
        return redirect(f"{assignment.topic.get_absolute_url()}#topshiriq-assignment-{assignment.pk}")
    mine = list(assignment.submissions.filter(student=user).order_by("-submitted_at"))
    latest = mine[0] if mine else None
    blocked = ""
    if not state.can_act:
        blocked = get_text("quiz_msg.kurs_yakunlangan_topshiriq_topshirib_bolmaydi")
    elif latest and latest.passed:
        blocked = get_text("quiz_msg.siz_bu_topshiriqdan_muvaffaqiyatli_otgansiz")
    elif latest and latest.status == Submission.Status.SUBMITTED:
        blocked = get_text("quiz_msg.oxirgi_ishingiz_tekshirilmoqda_baholangach_qa")
    form = None
    if not blocked:
        form = SubmissionForm(request.POST or None, request.FILES or None, initial={"method": "zip"})
        if request.method == "POST" and form.is_valid():
            sub = _create_submission(request, assignment, form)
            messages.success(request, get_text("quiz_msg.ishingiz_yuborildi"))
            if sub.snapshot_error:
                messages.warning(request, sub.snapshot_error)
            return redirect(sub)
    return render(request, "assessments/assignment_detail.html", {
        "assignment": assignment, "course": course, "criteria": criteria, "form": form, "blocked": blocked, "mine": mine, "manage": False,
        "due": assignment.due_at(user), **(student_chat("assignment", assignment, user) if state.enrolled and chat_enabled() else {}),
    })


# =============================================================== TEKSHIRISH, CODE REVIEW
@login_required
def submission_detail(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("assignment__course", "student", "graded_by"), pk=pk)
    assignment, course, user = sub.assignment, sub.assignment.course, request.user
    manager = can_grade(user, course, sub.student)
    if sub.student_id != user.id and not manager:
        raise PermissionDenied

    return render(request, "assessments/submission_detail.html", {
        "work_files": sub.all_files(),
        "sub": sub, "assignment": assignment, "course": course, "manage": manager,
        "scores": sub.scores.select_related("criterion"),
        "comment_form": ReviewCommentForm() if manager else None,
        "auto": autocheck.run_context(sub, manager), **code_context(sub, manager, request.GET),
    })


@login_required
def submission_code(request, pk):
    """Ishning kodi va izohlari (HTML bo'lagi): fayl yoki qator bosilganda sahifa almashmasdan yangilanadi (assets/src/code.js)."""
    sub = get_object_or_404(Submission.objects.select_related("assignment__course", "student"), pk=pk)
    manager = can_grade(request.user, sub.assignment.course, sub.student)
    if sub.student_id != request.user.id and not manager:
        raise PermissionDenied
    return render(request, "assessments/_code_view.html", code_context(sub, manager, request.GET))


@teacher_required
def submission_grade(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("assignment__course", "student"), pk=pk)
    assignment, course = sub.assignment, sub.assignment.course
    _grade_student(request, course, sub.student)
    criteria = list(assignment.criteria.all())
    if not criteria:
        messages.warning(request, get_text("course_msg.avval_topshiriqqa_rubrika_mezonlarini_qoshing"))
        return redirect("assessments:assignment_edit", pk=assignment.pk)
    initial = {s.criterion_id: (s.score, s.comment) for s in sub.scores.all()}
    run = getattr(sub, "code_run", None)
    if not initial and run and run.percent is not None:         # tizim taklif qilgan ball tayyor turadi, o'qituvchi o'zgartira oladi
        initial = {c.pk: (score, "") for c, score in autocheck.suggested_scores(sub, run.percent)}
    form = GradeForm(request.POST or None, criteria=criteria, initial_scores=initial, initial={"teacher_comment": sub.teacher_comment})
    if request.method == "POST" and form.is_valid():
        grade_submission(sub, request.user, form.scores(), form.cleaned_data["teacher_comment"])
        messages.success(request, get_text("quiz_msg.baho_saqlandi"))
        return redirect(sub)
    return render(request, "assessments/submission_grade.html", {"form": form, "sub": sub, "assignment": assignment, "course": course})


@teacher_required
@require_POST
def review_comment_add(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("assignment__course"), pk=pk)
    _grade_student(request, sub.assignment.course, sub.student)
    form = ReviewCommentForm(request.POST)
    path, here = request.POST.get("file_path", ""), "bolak" in request.POST       # bolak — kod oynasining o'zi yangilanadi, sahifa emas
    if form.is_valid():
        d = form.cleaned_data
        ReviewComment.objects.create(submission=sub, author=request.user, file_path=d["file_path"], line_start=d["line_start"],
                                     line_end=d["line_end"], text=d["text"])
        notify(sub.student, lazy_text("notice.oqituvchi_kodingizga_izoh_qoldirdi", topshiriq=lazy_field(sub.assignment)), sub.get_absolute_url(), kind="grade")
        if not here:
            messages.success(request, get_text("quiz_msg.izoh_qoshildi"))
    else:
        error = get_text("quiz_msg.izoh_qoshilmadi") + " " + "; ".join(e for errs in form.errors.values() for e in errs)
        if here:
            return JsonResponse({"error": error}, status=400)
        messages.error(request, error)
    return _code_page(sub, path, here)


@teacher_required
@require_POST
def review_comment_delete(request, pk):
    comment = get_object_or_404(ReviewComment.objects.select_related("submission__assignment__course"), pk=pk)
    _grade_student(request, comment.submission.assignment.course, comment.submission.student)
    sub, path = comment.submission, comment.file_path
    comment.delete()
    return _code_page(sub, path, "bolak" in request.POST)


def _code_page(sub, path, here):
    page = reverse("assessments:submission_code", args=[sub.pk]) if here else sub.get_absolute_url()
    return redirect(f"{page}?{urlencode({'path': path})}")


# =============================================================== OCHIQ SAVOLLAR (mavzu ichida)
@teacher_required
def open_question_create(request, pk):
    topic = get_object_or_404(Topic.objects.select_related("module__course"), pk=pk)
    course = _manage_course(request, topic.module.course)
    form = OpenQuestionForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        q = form.save(commit=False)
        q.course, q.topic = course, topic
        _auto_order(topic.open_questions, q)
        q.save()
        form.save_key_files()
        messages.success(request, get_text("quiz_msg.savol_qoshildi"))
        return redirect(topic)
    return render(request, "form_page.html", {"form": form, "title": get_text("quiz_msg.yangi_savol_2", mavzu=topic.title), "multipart": True})


@teacher_required
def open_question_edit(request, pk):
    q = get_object_or_404(OpenQuestion.objects.select_related("course", "topic"), pk=pk)
    _manage_course(request, q.course)
    form = OpenQuestionForm(request.POST or None, request.FILES or None, instance=q)
    if request.method == "POST" and form.is_valid():
        form.save()
        form.save_key_files()
        messages.success(request, get_text("quiz_msg.savol_yangilandi"))
        _scan_if_enabled(request, form, q)
        return redirect(q.topic)
    return render(request, "form_page.html", {"form": form, "title": get_text("quiz_msg.savolni_tahrirlash"), "multipart": True})


@teacher_required
def open_question_delete(request, pk):
    q = get_object_or_404(OpenQuestion.objects.select_related("course", "topic"), pk=pk)
    return delete_to_trash(request, q, q.course, get_text("check.ochiq_savol"), "question", q.topic)


# =============================================================== TALABANING JAVOBI (dars sahifasidan)
@student_required
@require_POST
def answer_submit(request, kind, pk):
    """Topshiriq yoki savol javobi. Sahifa skripti yuborsa, yangilangan javob qutisi (HTML) yoki {"error"} qaytadi; aks holda sahifaning o'ziga."""
    model = {"assignment": Assignment, "question": OpenQuestion}.get(kind)
    if model is None:
        raise Http404
    item = get_object_or_404(model.objects.select_related("course", "topic__module__course"), pk=pk, topic__isnull=False)
    user, course = request.user, item.course
    here, by_script = f"{item.topic.get_absolute_url()}#topshiriq-{kind}-{pk}", request.headers.get("X-Requested-With") == "fetch"

    def refuse(text, to=here, status=400):
        if by_script:
            return JsonResponse({"error": str(text)}, status=status)
        messages.warning(request, text)
        return redirect(to)

    if not course.is_published:
        raise PermissionDenied
    state = CourseState(user, course)
    acc = state.topic_access(item.topic)
    if not acc:
        return refuse(acc.reason, course)
    if not state.can_act:
        return refuse(get_text("course_msg.kurs_yakunlangan_faqat_korish_rejimi"))
    remove = {int(n) for n in request.POST.getlist("remove") if n.isdecimal()}
    form = AnswerForm(request.POST, request.FILES, kept=len(answers.kept_files(kind, answers.current(kind, item, user), remove)))
    if not form.is_valid():
        return refuse(" ".join(word(e) for errors in form.errors.values() for e in errors))
    try:
        work = answers.submit(kind, item, user, form.cleaned_data["text"], form.cleaned_data["files"], remove, request.POST.get("work"))
    except answers.Changed:
        return refuse(get_text("quiz_msg.javob_ozgargan"), status=409)
    if work is None:
        return refuse(get_text("quiz_msg.siz_bu_topshiriqdan_muvaffaqiyatli_otgansiz" if kind == "assignment" else "quiz_msg.siz_bu_savoldan_otgansiz"))
    if by_script:
        return render(request, "courses/_answer_box.html", {"b": answers.box(kind, item, work, open_=True)})
    messages.success(request, get_text("quiz_msg.javobingiz_yuborildi"))
    return redirect(here)


@login_required
def answer_file(request, pk):
    """Javob fayli. Rasm sahifada ko'rinadi, qolgani faqat yuklab olinadi. Namunaviy javob fayli faqat kurs o'qituvchilariga."""
    f = get_object_or_404(AnswerFile.objects.select_related(
        "submission__assignment__course", "submission__student", "answer__question__course", "answer__student", "assignment__course", "question__course"), pk=pk)
    user = request.user
    if f.submission_id or f.answer_id:
        work = f.submission or f.answer
        course = work.assignment.course if f.submission_id else work.question.course
        allowed = work.student_id == user.pk or can_grade(user, course, work.student)
    else:
        allowed = (f.assignment or f.question).course.can_manage(user)
    if not allowed:
        raise PermissionDenied
    return attachment_response(request, f)


@teacher_required
def open_question_answers(request, pk):
    q = get_object_or_404(OpenQuestion.objects.select_related("course", "topic"), pk=pk)
    _manage_course(request, q.course)
    rows = [(a, OpenGradeForm(question=q, initial={"score": a.score, "feedback": a.feedback})) for a in only_visible(q.answers, request.user, "question__course").select_related("student")]
    return render(request, "assessments/open_answers.html", {"q": q, "rows": rows, "course": q.course})


@teacher_required
@require_POST
def open_answer_grade(request, pk):
    answer = get_object_or_404(OpenAnswer.objects.select_related("question__course", "question__topic", "student"), pk=pk)
    q = answer.question
    _grade_student(request, q.course, answer.student)
    form = OpenGradeForm(request.POST, question=q)
    if form.is_valid():
        grade_open_answer(answer, request.user, form.cleaned_data["score"], form.cleaned_data["feedback"])
        messages.success(request, get_text("quiz_msg.baho_saqlandi"))
    else:
        messages.error(request, get_text("quiz_msg.bahoni_saqlab_bolmadi") + " " + "; ".join(e for errs in form.errors.values() for e in errs))
    return redirect("assessments:open_question_answers", pk=q.pk)
