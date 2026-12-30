"""Dars ostidagi topshiriqlar: raqamli menyu, har bir topshiriqning alohida chati va 5 yulduzli bahosi.

Mavzudagi test, topshiriq va ochiq savollar bitta tartibda raqamlanadi (1-topshiriq, 2-topshiriq…). Test o'z sahifasida ishlanadi, qolganlarining javobi
chat tepasidagi formadan yuboriladi (assessments/answers.py); chatning o'zi faqat savol uchun, baholanmaydi. Kalit — "quiz-3",
"assignment-7", "question-2"; sahifada `#topshiriq-<kalit>` shu topshiriqni ochadi. O'qituvchi ishlarni alohida
baholash bo'limida ko'radi (assessments/desk.py), shu yerdagi review_context va task_grade esa bitta ishni ochadi va baholaydi.

Bahoni kursni boshqaradigan o'qituvchi yoki administrator qo'yadi; chatga kursning chat javobgarlari kiradi.
"""
from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from accounts.models import User
from accounts.permissions import student_required, teacher_required
from accounts.richtext import RichTextFormField, excerpt
from assessments import autocheck
from assessments.code_review import code_context
from assessments.models import Assignment, Attempt, Extension, GradeChange, OpenAnswer, OpenQuestion, Quiz, Submission
from assessments.practice import answers_open
from assessments.services import STARS, grade_open_answer, grade_submission, split_by_criteria, stars_to_score
from community import chat
from community.models import ChatRoom
from community.notify import notify
from design.texts import get_text, lazy_text
from gamification import services as gamification

from .access import CourseState, can_grade
from .services import grading_url

MAX_EXTENSION = 366          # kun: xato yozilgan yil o'tib ketmasin
MODELS = {"quiz": Quiz, "assignment": Assignment, "question": OpenQuestion}
LABEL_KEYS = {"quiz": "common.test_2", "assignment": "common.topshiriq_2", "question": "common.savol_2"}


def can_answer(user, course, student=None):
    """Foydalanuvchi shu talabaning (berilmasa, kursdagi biror talabaning) chatlariga kira oladimi."""
    return chat.chat_enabled() and (user.is_platform_admin or chat.is_responder(user, course, student))


def _get_item(kind, pk, in_lesson=True):
    if kind not in MODELS:
        raise Http404
    item = get_object_or_404(MODELS[kind].objects.select_related("course__teacher", "topic__module__course__teacher"), pk=pk)
    if in_lesson and item.topic_id is None:
        raise Http404   # modul va kurs darajasidagi elementlar dars sahifasida ko'rinmaydi
    return item


# ------------------------------------------------------------------ Talaba
def decorate(items, user, topic):
    """Talaba elementlariga tartib raqami, kalit va o'qilmagan xabarlar sonini qo'shadi."""
    rooms = {r.id: r.item_key for r in ChatRoom.objects.filter(kind=ChatRoom.Kind.ITEM, topic=topic, student=user)}
    unread = {rooms[rid]: n for rid, n in chat.unread_by_room(user, rooms).items()}
    for n, it in enumerate(items, start=1):
        it["n"], it["key"] = n, f"{it['kind']}-{it['obj'].pk}"
        it["unread"] = unread.get(it["key"], 0)
    return items


@student_required
def task_chat(request, kind, pk):
    """Topshiriq chati (HTML bo'lagi) — talaba topshiriqni ochganda yuklanadi."""
    item, user = _get_item(kind, pk), request.user
    course = item.topic.module.course
    state = CourseState(user, course)
    if not (course.is_published and state.enrolled and state.topic_access(item.topic) and chat.chat_enabled()):
        raise PermissionDenied
    names = ", ".join(r.display_name for r in chat.responders(course, user))
    return render(request, "partials/chat_widget.html", {
        "room": chat.item_room(kind, item, user), "chat_title": get_text("lesson.task_chat"), "chat_placeholder": get_text("lesson.savol_yozing"),
        "chat_subtitle": f"{get_text('talk.javob_beruvchilar')}: {names}",
    })


# ------------------------------------------------------------------ O'qituvchi
def best_attempts(quizzes, **who):
    """{(test_id, talaba_id): eng yaxshi urinish}"""
    best = {}
    for at in Attempt.objects.filter(quiz__in=quizzes, **who).order_by("submitted_at", "id"):
        key = (at.quiz_id, at.student_id)
        if key not in best or at.score > best[key].score:
            best[key] = at
    return best


def work_result(kind, work, item):
    """Ishning ro'yxat va baho oynasi uchun umumiy ko'rinishi."""
    if work is None:
        return {"score": None, "max": item.max_score, "status": "none", "label": get_text("course_msg.ish_yoq")}
    if kind == "quiz":
        score, graded, passed = work.score, True, work.passed
    elif kind == "assignment":
        score, graded, passed = work.total_score, work.status == Submission.Status.GRADED, work.passed
    else:
        score, graded, passed = work.score, work.status == OpenAnswer.Status.GRADED, work.passed
    if not graded:
        return {"score": None, "max": item.max_score, "status": "pending", "label": get_text("course_msg.tekshirish_kerak")}
    return {"score": score, "max": item.max_score, "status": "passed" if passed else "failed", "label": get_text("course_msg.otdi") if passed else get_text("course_msg.otmadi")}


def review_context(request, kind, pk, student_id):
    """Bitta talabaning ishi va bahosi. Modul va kurs yakunidagi topshiriqlar ham shu yerda baholanadi."""
    item = _get_item(kind, pk, in_lesson=False)
    course, user = item.course, request.user
    if not (course.can_manage(user) or can_answer(user, course)):
        raise PermissionDenied
    student = get_object_or_404(User, pk=student_id, enrollments__course=course)
    manage, answers = can_grade(user, course, student), can_answer(user, course, student)
    if not (manage or answers):
        raise PermissionDenied
    work = None
    if manage:
        if kind == "quiz":
            work = best_attempts([item], student=student).get((item.pk, student.pk))
        elif kind == "assignment":
            work = Submission.objects.filter(assignment=item, student=student).order_by("-submitted_at", "-id").first()
        else:
            work = OpenAnswer.objects.filter(question=item, student=student).first()
    ctx = {"kind": kind, "item": item, "student": student, "work": work, "manage": manage, "answers": answers}
    ctx["result"] = work_result(kind, work, item)
    if manage:
        ctx["extra"] = extra_context(kind, item, student)
        history = list(GradeChange.objects.filter(student=student, **{kind: item}).select_related("by"))
        ctx["history"] = history if len(history) > 1 or any(h.old is not None for h in history) else []
    ctx["gradable"] = kind != "quiz" and work is not None
    if ctx["gradable"]:
        score = ctx["result"]["score"]
        ctx["chosen"] = round(score / item.max_score * STARS) if score is not None and item.max_score else 0
        ctx["options"] = [(n, stars_to_score(n, item.max_score)) for n in range(1, STARS + 1)]
        # o'qituvchi ko'rmagan (keyin yuborilgan) ish baholanib qolmasligi uchun
        ctx["version"] = f"{work.pk}-{work.submitted_at.timestamp()}"
        ctx["saved_comments"] = list(user.saved_comments.all())
        ctx["feedback"] = work.teacher_comment if kind == "assignment" else work.feedback
    if work is not None and kind == "assignment":
        ctx["sub"], ctx["auto"] = work, autocheck.run_context(work, manage)
        if ctx["auto"] and ctx["auto"]["suggested"]:            # tizim taklif qilgan ball baho oynasida tayyor turadi
            ctx["suggested"] = ctx["auto"]["score"]
            ctx["chosen"] = round(ctx["suggested"] / item.max_score * STARS) if item.max_score else 0
    return ctx


def extra_context(kind, item, student):
    """Shu talabaning muddati yoki urinishlari va o'qituvchi uni kengaytira oladimi (courses/_extra.html). Kerak bo'lmasa — None.

    Kurs tugagan yoki talaba uni yakunlagan bo'lsa, u baribir topshira olmaydi: ended — tugma o'rniga shu sabab chiqadi."""
    course, today = item.course, timezone.localdate()
    finished = course.enrollments.filter(student=student, status="completed").exists()
    if kind == "assignment":
        due = item.due_at(student)
        if due is None:
            return None
        first = max(today, timezone.localtime(due).date()) + timedelta(days=1)
        last = min(first + timedelta(days=MAX_EXTENSION), course.end_date or date.max)
        common = item.due_at(student, {})
        return {"due": due, "common": common if common != due else None, "first": first, "last": last, "suggested": min(first + timedelta(days=2), last),
                "ended": finished or first > last, "late": due < timezone.now()}
    if kind == "quiz" and item.max_attempts and item.kind != Quiz.Kind.PRETEST:
        attempts = list(item.attempts.filter(student=student).select_related("student"))
        allowed = item.attempts_allowed(student)
        return {"used": len(attempts), "allowed": allowed, "added": allowed - item.max_attempts, "seen": answers_open(item, attempts),
                "ended": finished or bool(course.end_date and today > course.end_date)}
    return None


def review_room(ctx):
    """Ish yonidagi chat. Modul va kurs yakunidagi topshiriqlarning o'z chati yo'q — talabaning kurs chati ochiladi."""
    if not ctx["answers"]:
        return None
    if ctx["item"].topic_id is None:
        return chat.course_room(ctx["item"].course, ctx["student"])
    return chat.item_room(ctx["kind"], ctx["item"], ctx["student"])


def work_view(request, ctx):
    """Baholash oynasi: bitta ish, yonidagi chat va shu yerning o'zida ochiladigan kod."""
    ctx["room"] = review_room(ctx)
    if ctx.get("sub"):
        ctx.update(code_context(ctx["sub"], ctx["manage"], request.GET))
    return ctx


@teacher_required
def task_review(request, kind, pk, student_id):
    """Bitta talabaning ishi, bahosi va chati (HTML bo'lagi) — talaba yangi ish yuborganda baholash sahifasi ishni shundan yangilaydi."""
    return render(request, "courses/task_review.html", work_view(request, review_context(request, kind, pk, student_id)))


def _posted_score(data, top):
    """Aniq ball (score) yoki yulduzlar (stars). Yaroqsiz bo'lsa — None."""
    score, stars = data.get("score", ""), data.get("stars", "")
    if score.isdecimal() and int(score) <= top:
        return int(score)
    if not score and stars in {str(n) for n in range(1, STARS + 1)}:
        return stars_to_score(int(stars), top)
    return None


@teacher_required
@require_POST
def task_grade(request, kind, pk, student_id):
    """Aniq ball yoki yulduzlar bilan baholash. Topshiriqda ball rubrika mezonlariga vazniga mos taqsimlanadi."""
    ctx = review_context(request, kind, pk, student_id)
    if not ctx["manage"]:
        raise PermissionDenied
    if not ctx["gradable"]:
        return JsonResponse({"error": get_text("course_msg.baholash_uchun_talabaning_ishi_yoq")}, status=400)
    item, work = ctx["item"], ctx["work"]
    score = _posted_score(request.POST, item.max_score)
    if score is None:
        return JsonResponse({"error": get_text("course_msg.ball_kiriting", maksimal=item.max_score)}, status=400)
    if request.POST.get("work") != ctx["version"]:
        return JsonResponse({"error": get_text("course_msg.talaba_yangi_ish_yuborgan_sahifani")}, status=409)
    comment = RichTextFormField(required=False).clean(request.POST.get("comment", "")) or ctx["feedback"]
    if kind == "assignment":
        criteria = list(item.criteria.all())
        if not criteria:
            return JsonResponse({"error": get_text("course_msg.avval_topshiriqqa_rubrika_mezonlarini_qoshing")}, status=400)
        grade_submission(work, request.user, [(c, s, None) for c, s in zip(criteria, split_by_criteria(criteria, score))], comment)
    else:
        grade_open_answer(work, request.user, score, comment)
    return render(request, "courses/task_grade_box.html", review_context(request, kind, pk, student_id))


@teacher_required
@require_POST
def task_extend(request, kind, pk, student_id):
    """Faqat shu talabaga: topshiriqda muddatni uzaytirish (sana), testda yana bir urinish. Talaba xabar oladi."""
    ctx = review_context(request, kind, pk, student_id)
    if not ctx["manage"]:
        raise PermissionDenied
    item, student, extra = ctx["item"], ctx["student"], ctx["extra"]
    page = redirect(grading_url(item.course, f"{kind}-{item.pk}", student.pk))
    if extra is None:
        raise Http404
    if extra["ended"]:
        messages.warning(request, get_text("extra.kurs_tugagan"))
        return page
    if kind == "quiz":
        with transaction.atomic():
            row, _ = Extension.objects.select_for_update(of=("self",)).get_or_create(student=student, quiz=item)
            row.attempts, row.given_by = row.attempts + 1, request.user
            row.save()
        notify(student, lazy_text("notice.urinish_qoshildi", test=item.title), item.get_absolute_url(), kind="grade")
        messages.success(request, get_text("extra.urinish_qoshildi", ism=student.display_name))
        return page
    try:
        day = parse_date(request.POST.get("sana", ""))
    except ValueError:                  # 31-fevral
        day = None
    if day is None or not extra["first"] <= day <= extra["last"]:
        messages.warning(request, get_text("extra.sana_xato", dan=f"{extra['first']:%d.%m.%Y}", gacha=f"{extra['last']:%d.%m.%Y}"))
        return page
    due = timezone.make_aware(datetime.combine(day, time.max))
    Extension.objects.update_or_create(student=student, assignment=item, defaults={"due_at": due, "given_by": request.user})
    Submission.objects.filter(assignment=item, student=student, is_late=True, submitted_at__lte=due).update(is_late=False)
    gamification.check(student, item.course)
    url = f"{item.topic.get_absolute_url()}#topshiriq-assignment-{item.pk}" if item.topic_id else item.get_absolute_url()
    notify(student, lazy_text("notice.muddat_uzaytirildi", topshiriq=item.title, sana=f"{day:%d.%m.%Y}"), url, kind="grade")
    messages.success(request, get_text("extra.muddat_uzaytirildi", ism=student.display_name, sana=f"{day:%d.%m.%Y}"))
    return page
