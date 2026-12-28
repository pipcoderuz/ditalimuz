import hashlib
import time
from collections import Counter, defaultdict
from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Exists, Max, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import student_required, teacher_required
from accounts.richtext import highlight_lines
from community.chat import chat_enabled
from community.notify import notify, notify_many
from courses.access import CourseState, can_grade, only_visible, teachers_of, visible_enrollments
from courses.models import Course, Module, Topic
from courses.services import grading_url, touch
from design.texts import get_text, lazy_text, word
from gamification import services as gamification

from . import autocheck, codeutils
from .forms import (
    AssignmentForm, ChoiceFormSet, CriteriaFormSet, GradeForm, OpenAnswerForm, OpenGradeForm, OpenQuestionForm, QuestionForm,
    QuizForm, ReviewCommentForm, SubmissionForm,
)
from .github import fetch_snapshot, parse_repo
from .grading import grade_quiz
from .models import (
    Assignment, Attempt, OpenAnswer, OpenQuestion, PlagiarismFlag, Question, Quiz, ReviewComment, Submission,
)
from .services import after_pass, grade_open_answer, grade_submission, process_submission


DOC_EXTENSIONS = (".md", ".txt", ".json", ".yml", ".yaml", ".xml")


def _default_review_file(paths):
    """Code review'da birinchi ochiladigan fayl: hujjat/sozlama emas, haqiqiy manba kodi (bo'lsa)."""
    for path in paths:
        if not path.lower().endswith(DOC_EXTENSIONS):
            return path
    return paths[0] if paths else ""


def _manage_course(request, course):
    if not course.can_manage(request.user):
        raise PermissionDenied
    return course


def _grade_student(request, course, student):
    if not can_grade(request.user, course, student):
        raise PermissionDenied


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
@require_POST
def quiz_delete(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course"), pk=pk)
    _manage_course(request, quiz.course)
    quiz.delete()
    messages.info(request, get_text("quiz_msg.test_ochirildi"))
    return redirect(quiz.course)


def _question_view(request, quiz, question=None):
    course = quiz.course
    form = QuestionForm(request.POST or None, instance=question, course=course)
    formset = ChoiceFormSet(request.POST or None, instance=question if question else Question(quiz=quiz))
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        if form.cleaned_data["kind"] == Question.Kind.SINGLE and formset.correct_count() != 1:
            form.add_error("kind", get_text("quiz_msg.bitta_togri_javob_turida_aynan"))
        else:
            with transaction.atomic():
                q = form.save(commit=False)
                q.quiz = quiz
                _auto_order(quiz.questions, q)
                q.save()
                formset.instance = q
                formset.save()
            messages.success(request, get_text("quiz_msg.savol_saqlandi"))
            return redirect(quiz)
    return render(request, "assessments/question_form.html", {
        "form": form, "formset": formset, "quiz": quiz, "title": get_text("quiz_msg.savolni_tahrirlash") if question else get_text("quiz_msg.yangi_savol"),
    })


@teacher_required
def question_create(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course"), pk=pk)
    _manage_course(request, quiz.course)
    return _question_view(request, quiz)


@teacher_required
def question_edit(request, pk):
    question = get_object_or_404(Question.objects.select_related("quiz__course"), pk=pk)
    _manage_course(request, question.quiz.course)
    return _question_view(request, question.quiz, question)


@teacher_required
@require_POST
def question_delete(request, pk):
    question = get_object_or_404(Question.objects.select_related("quiz__course"), pk=pk)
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
        return render(request, "assessments/quiz_detail.html", {"quiz": quiz, "course": course, "questions": questions, "manage": True})

    state = CourseState(user, course)
    acc = state.quiz_access(quiz)
    if not acc:
        messages.warning(request, acc.reason)
        return redirect(course)
    attempts = list(quiz.attempts.filter(student=user))
    left = None if not quiz.max_attempts else max(0, quiz.max_attempts - len(attempts))
    return render(request, "assessments/quiz_detail.html", {
        "quiz": quiz, "course": course, "attempts": attempts, "left": left, "state": state, "manage": False,
        "best": max((a.score for a in attempts), default=None),
        "can_take": state.can_act and (left is None or left > 0) and quiz.questions.exists(),
    })


@student_required
def quiz_take(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course", "module", "topic"), pk=pk)
    course, user = quiz.course, request.user
    state = CourseState(user, course)
    acc = state.quiz_access(quiz)
    if not acc:
        messages.warning(request, acc.reason)
        return redirect(course)
    if not state.can_act:
        messages.warning(request, get_text("quiz_msg.kurs_yakunlangan_testlarni_faqat_korish"))
        return redirect(quiz)
    used = quiz.attempts.filter(student=user).count()
    if quiz.max_attempts and used >= quiz.max_attempts:
        messages.warning(request, get_text("quiz.urinishlar_tugagan"))
        return redirect(quiz)
    questions = list(quiz.questions.prefetch_related("choices"))
    if not questions:
        messages.warning(request, get_text("quiz.bu_testda_hali_savollar_yoq"))
        return redirect(quiz)

    if request.method == "POST":
        try:
            payload = signing.loads(request.POST.get("token", ""), salt="quiz", max_age=60 * 60 * 6)
            valid = payload["q"] == quiz.pk and payload["u"] == user.pk
            started = datetime.fromtimestamp(payload["t"], tz=timezone.get_current_timezone())
        except (signing.BadSignature, KeyError):
            valid = False
        if not valid:
            if quiz.time_limit_minutes:   # vaqtli testda boshlangan payt isbotlanmasa — qabul qilinmaydi
                messages.error(request, get_text("quiz_msg.test_boshlangan_vaqtni_aniqlab_bolmadi"))
                return redirect("assessments:quiz_take", pk=quiz.pk)
            started = timezone.now()
        if quiz.time_limit_minutes and (timezone.now() - started).total_seconds() > quiz.time_limit_minutes * 60 + 120:
            messages.error(request, get_text("quiz_msg.vaqt_tugagan_testni_qaytadan_boshlang"))
            return redirect("assessments:quiz_take", pk=quiz.pk)
        attempt = grade_quiz(quiz, user, request.POST, started)
        touch(user, course)
        gamification.after_attempt(attempt)
        if attempt.passed and quiz.kind != Quiz.Kind.PRETEST:
            after_pass(user, course, quiz.module)
        return redirect(attempt)

    touch(user, course)
    token = signing.dumps({"t": time.time(), "q": quiz.pk, "u": user.pk}, salt="quiz")
    return render(request, "assessments/quiz_take.html", {"quiz": quiz, "questions": questions, "token": token, "course": course})


@login_required
def attempt_result(request, pk):
    attempt = get_object_or_404(Attempt.objects.select_related("quiz__course", "student"), pk=pk)
    quiz, user = attempt.quiz, request.user
    manager = can_grade(user, quiz.course, attempt.student)
    if attempt.student_id != user.id and not manager:
        raise PermissionDenied
    used = quiz.attempts.filter(student=attempt.student).count()
    exhausted = bool(quiz.max_attempts) and used >= quiz.max_attempts
    is_pretest = quiz.kind == Quiz.Kind.PRETEST
    reveal = manager or (not is_pretest and (attempt.passed or exhausted))
    answers = attempt.answers.select_related("question__competency").prefetch_related("question__choices")
    return render(request, "assessments/attempt_result.html", {
        "attempt": attempt, "quiz": quiz, "answers": answers, "reveal": reveal, "show_marks": not is_pretest or manager,
        "exhausted": exhausted, "course": quiz.course,
    })


# =============================================================== TOPSHIRIQLAR (boshqaruv)
def _assignment_view(request, course, assignment=None, kind=None, module=None, topic=None):
    form = AssignmentForm(request.POST or None, instance=assignment, kind=kind)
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
        messages.success(request, get_text("quiz_msg.topshiriq_saqlandi"))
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
@require_POST
def assignment_delete(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related("course"), pk=pk)
    _manage_course(request, assignment.course)
    assignment.delete()
    messages.info(request, get_text("quiz_msg.topshiriq_ochirildi"))
    return redirect(assignment.course)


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
            "assignment": assignment, "course": course, "criteria": criteria, "manage": True,
            "latest": list(latest.values()), "open_flags": assignment.plagiarism_flags.filter(status="open").count(),
        })

    state = CourseState(user, course)
    acc = state.assignment_access(assignment)
    if not acc:
        messages.warning(request, acc.reason)
        return redirect(course)
    if request.method == "GET" and assignment.topic_id and state.enrolled and chat_enabled():         # mavzu topshirig'i dars ostidagi chatdan topshiriladi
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
        "due": assignment.due_at(user),
    })


# =============================================================== TEKSHIRISH, CODE REVIEW
@login_required
def submission_detail(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("assignment__course", "student", "graded_by"), pk=pk)
    assignment, course, user = sub.assignment, sub.assignment.course, request.user
    manager = can_grade(user, course, sub.student)
    if sub.student_id != user.id and not manager:
        raise PermissionDenied

    files = codeutils.submission_sources(sub)
    paths = [p for p, _ in files]
    path = request.GET.get("path") or _default_review_file(paths)
    text = dict(files).get(path, "")
    comments = list(sub.review_comments.select_related("author"))
    by_line = defaultdict(list)
    for c in comments:
        if c.file_path == path:
            by_line[c.line_start].append(c)
    # Kod Pygments bilan ranglanadi; har qator mustaqil, yopiq HTML
    html_lines = highlight_lines(text, filename=path)[:3000]
    rows = [{"n": i, "html": h, "comments": by_line.get(i, [])} for i, h in enumerate(html_lines, start=1)]
    counts = Counter(c.file_path for c in comments)
    flags = []
    if manager:
        flags = PlagiarismFlag.objects.filter(Q(submission_a=sub) | Q(submission_b=sub)).select_related(
            "submission_a__student", "submission_b__student"
        )
    prefill = {"file_path": path, "line_start": request.GET.get("line") or ""}
    return render(request, "assessments/submission_detail.html", {
        "chat_files": [a for m in sub.chat_messages.prefetch_related("attachments") for a in m.attachments.all()],
        "sub": sub, "assignment": assignment, "course": course, "manage": manager,
        "files": [(p, counts.get(p, 0)) for p in paths], "path": path, "rows": rows,
        "scores": sub.scores.select_related("criterion"),
        "extra_comments": [c for c in comments if c.file_path not in paths],
        "comment_form": ReviewCommentForm(initial=prefill) if manager else None,
        "flags": flags, "has_files": bool(files), "auto": autocheck.run_context(sub, manager),
    })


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
    path = request.POST.get("file_path", "")
    if form.is_valid():
        d = form.cleaned_data
        ReviewComment.objects.create(submission=sub, author=request.user, file_path=d["file_path"], line_start=d["line_start"],
                                     line_end=d["line_end"], text=d["text"])
        notify(sub.student, lazy_text("notice.oqituvchi_kodingizga_izoh_qoldirdi", topshiriq=sub.assignment.title), sub.get_absolute_url())
        messages.success(request, get_text("quiz_msg.izoh_qoshildi"))
    else:
        messages.error(request, get_text("quiz_msg.izoh_qoshilmadi") + " " + "; ".join(e for errs in form.errors.values() for e in errs))
    return redirect(f"{sub.get_absolute_url()}?path={path}")


@teacher_required
@require_POST
def review_comment_delete(request, pk):
    comment = get_object_or_404(ReviewComment.objects.select_related("submission__assignment__course"), pk=pk)
    _grade_student(request, comment.submission.assignment.course, comment.submission.student)
    sub, path = comment.submission, comment.file_path
    comment.delete()
    return redirect(f"{sub.get_absolute_url()}?path={path}")


# =============================================================== OCHIQ SAVOLLAR (mavzu ichida)
@teacher_required
def open_question_create(request, pk):
    topic = get_object_or_404(Topic.objects.select_related("module__course"), pk=pk)
    course = _manage_course(request, topic.module.course)
    form = OpenQuestionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        q = form.save(commit=False)
        q.course, q.topic = course, topic
        _auto_order(topic.open_questions, q)
        q.save()
        messages.success(request, get_text("quiz_msg.savol_qoshildi"))
        return redirect(topic)
    return render(request, "form_page.html", {"form": form, "title": get_text("quiz_msg.yangi_savol_2", mavzu=topic.title)})


@teacher_required
def open_question_edit(request, pk):
    q = get_object_or_404(OpenQuestion.objects.select_related("course", "topic"), pk=pk)
    _manage_course(request, q.course)
    form = OpenQuestionForm(request.POST or None, instance=q)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, get_text("quiz_msg.savol_yangilandi"))
        return redirect(q.topic)
    return render(request, "form_page.html", {"form": form, "title": get_text("quiz_msg.savolni_tahrirlash")})


@teacher_required
@require_POST
def open_question_delete(request, pk):
    q = get_object_or_404(OpenQuestion.objects.select_related("course", "topic"), pk=pk)
    _manage_course(request, q.course)
    topic = q.topic
    q.delete()
    messages.info(request, get_text("quiz_msg.savol_ochirildi"))
    return redirect(topic)


@student_required
@require_POST
def open_answer_submit(request, pk):
    q = get_object_or_404(OpenQuestion.objects.select_related("course", "topic"), pk=pk)
    user = request.user
    here = f"{q.topic.get_absolute_url()}#topshiriq-question-{q.pk}"
    state = CourseState(user, q.course)
    acc = state.open_question_access(q)
    if not acc:
        messages.warning(request, acc.reason)
        return redirect(q.course)
    if not state.can_act:
        messages.warning(request, get_text("course_msg.kurs_yakunlangan_faqat_korish_rejimi"))
        return redirect(here)
    existing = OpenAnswer.objects.filter(question=q, student=user).first()
    if existing and existing.passed:
        messages.info(request, get_text("quiz_msg.siz_bu_savoldan_otgansiz"))
        return redirect(here)
    form = OpenAnswerForm(request.POST)
    if form.is_valid():
        OpenAnswer.objects.update_or_create(question=q, student=user, defaults={
            "text": form.cleaned_data["text"], "status": OpenAnswer.Status.SUBMITTED, "score": None, "passed": None,
            "feedback": "", "graded_by": None, "graded_at": None,
        })
        touch(user, q.course)
        notify_many(teachers_of(q.course, user), lazy_text("notice.mavzusidagi_savolga_javob_berdi", ism=user.display_name, mavzu=q.topic.title),
                    grading_url(q.course, f"question-{q.pk}", user.pk))
        messages.success(request, get_text("quiz_msg.javobingiz_yuborildi"))
    else:
        messages.error(request, get_text("quiz_msg.javob_bosh_bolishi_mumkin_emas"))
    return redirect(here)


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


# =============================================================== PLAGIAT
@teacher_required
def plagiarism_list(request):
    flags = PlagiarismFlag.objects.select_related("assignment__course", "submission_a__student", "submission_b__student")
    if not request.user.is_platform_admin:        # ikki talabadan biri o'ziniki bo'lsa yetarli
        seen = visible_enrollments(request.user, include_closed=True).filter(course__in=Course.objects.managed_by(request.user))
        flags = flags.filter(Q(Exists(seen.filter(course=OuterRef("assignment__course"), student=OuterRef("submission_a__student"))))
                             | Q(Exists(seen.filter(course=OuterRef("assignment__course"), student=OuterRef("submission_b__student")))))
    status = request.GET.get("holat", "open")
    if status in ("open", "dismissed", "confirmed"):
        flags = flags.filter(status=status)
    return render(request, "assessments/plagiarism_list.html", {"flags": flags, "status": status})


@teacher_required
@require_POST
def plagiarism_update(request, pk):
    flag = get_object_or_404(PlagiarismFlag.objects.select_related("assignment__course", "submission_a__student", "submission_b__student"), pk=pk)
    if not any(can_grade(request.user, flag.assignment.course, s.student) for s in (flag.submission_a, flag.submission_b)):
        raise PermissionDenied
    status = request.POST.get("status")
    if status in ("open", "dismissed", "confirmed"):
        flag.status = status
        flag.save(update_fields=["status"])
    return redirect("assessments:plagiarism_list")
