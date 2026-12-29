"""Dars ostidagi topshiriqlar: raqamli menyu, har bir topshiriqning alohida chati va 5 yulduzli bahosi.

Mavzudagi test, topshiriq va ochiq savollar bitta tartibda raqamlanadi (1-topshiriq, 2-topshiriq…). Test o'z sahifasida ishlanadi, qolganlari shu chatdan yuboriladi (assessments/chat_work.py). Kalit — "quiz-3",
"assignment-7", "question-2"; sahifada `#topshiriq-<kalit>` shu topshiriqni ochadi. O'qituvchi ishlarni alohida
baholash bo'limida ko'radi (assessments/desk.py), shu yerdagi review_context va task_grade esa bitta ishni ochadi va baholaydi.

Bahoni kursni boshqaradigan o'qituvchi yoki administrator qo'yadi; chatga kursning chat javobgarlari kiradi.
"""
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from accounts.models import User
from accounts.permissions import student_required, teacher_required
from accounts.richtext import RichTextFormField, excerpt
from assessments import autocheck
from assessments.chat_work import student_messages, work_from_chat
from assessments.code_review import code_context
from assessments.models import Assignment, Attempt, OpenAnswer, OpenQuestion, Quiz, Submission
from assessments.services import STARS, grade_open_answer, grade_submission, split_by_criteria, stars_to_score
from community import chat
from community.models import ChatRoom
from design.texts import get_text

from .access import CourseState, can_grade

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
        "room": chat.item_room(kind, item, user), "chat_title": get_text("lesson.task_chat"),
        "chat_placeholder": get_text("lesson.work_placeholder") if kind != "quiz" else "", "chat_subtitle": f"{get_text('talk.javob_beruvchilar')}: {names}",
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
    # talaba faqat matn yozgan bo'lsa ham baholanadi: ish yulduz qo'yilganda chatdan yig'iladi
    ctx["wrote"] = bool(manage and work is None and kind != "quiz"
                        and student_messages(kind, item, student).exists())
    ctx["gradable"] = manage and kind != "quiz" and (work is not None or ctx["wrote"])
    if ctx["gradable"]:
        score = ctx["result"]["score"]
        ctx["chosen"] = round(score / item.max_score * STARS) if score is not None and item.max_score else 0
        ctx["options"] = [(n, stars_to_score(n, item.max_score)) for n in range(1, STARS + 1)]
        # o'qituvchi ko'rmagan (keyin yuborilgan) ish baholanib qolmasligi uchun
        ctx["version"] = f"{work.pk}-{work.submitted_at.timestamp()}" if work else "chat"
        ctx["feedback"] = (work.teacher_comment if kind == "assignment" else work.feedback) if work else ""
    if work is not None and kind == "assignment":
        ctx["sub"], ctx["auto"] = work, autocheck.run_context(work, manage)
        if ctx["auto"] and ctx["auto"]["suggested"]:            # tizim taklif qilgan ball baho oynasida tayyor turadi
            ctx["suggested"] = ctx["auto"]["score"]
            ctx["chosen"] = round(ctx["suggested"] / item.max_score * STARS) if item.max_score else 0
        ctx["work_files"] = [a for m in work.chat_messages.prefetch_related("attachments") for a in m.attachments.all()]
    return ctx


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
        work = work or work_from_chat(kind, item, ctx["student"])
        grade_submission(work, request.user, [(c, s, None) for c, s in zip(criteria, split_by_criteria(criteria, score))], comment)
    else:
        work = work or work_from_chat(kind, item, ctx["student"])
        grade_open_answer(work, request.user, score, comment)
    return render(request, "courses/task_grade_box.html", review_context(request, kind, pk, student_id))
