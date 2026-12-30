import csv
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import F
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from courses.access import can_grade, visible_enrollments
from courses.models import Course, Enrollment

from design.texts import get_text, tr

from . import course_stats, services
from .behind import behind_groups, count_students, reason_text


def _parse_date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _filters(request):
    course = request.GET.get("kurs", "")
    return {
        "course_id": int(course) if course.isdigit() else None,
        "date_from": _parse_date(request.GET.get("dan")),
        "date_to": _parse_date(request.GET.get("gacha")),
        "state": request.GET.get("holat") or None,
        "gender": request.GET.get("jins") or None,
    }


def _my_overview(request):
    """Talaba: kurs tanlanadi va shu kursning hamma ko'rsatkichi bir oynada chiqadi (boshida — oxirgi o'qigan kursi)."""
    enrollments = list(Enrollment.objects.current().filter(student=request.user).select_related("course")
                       .order_by(F("last_activity_at").desc(nulls_last=True), "-enrolled_at"))
    chosen = request.GET.get("kurs", "")
    current = next((e.course for e in enrollments if str(e.course_id) == chosen), enrollments[0].course if enrollments else None)
    return render(request, "analytics/my_overview.html", {
        "courses": [e.course for e in enrollments], "course": current, "student": request.user, "can_open": False,
        "s": services.student_stats(request.user, current) if current else None})


@login_required
def overview(request):
    """«Statistika» menyusi: admin — platforma bo'yicha, o'qituvchi — o'z kurslari, talaba — o'z kursi."""
    if request.user.is_student:
        return _my_overview(request)
    f = _filters(request)
    data = services.overview(request.user, **f)
    series = data["series"]
    chart = {
        "months": series["months"],
        "enrolled": series["enrolled"], "started": series["started"], "completed": series["completed"],
        "registered": series.get("registered"),
        "courses": {"labels": [c["course"].title for c in data["per_course"][:10]], "enrolled": [c["enrolled"] for c in data["per_course"][:10]],
                    "completed": [c["completed"] for c in data["per_course"][:10]]},
    }
    return render(request, "analytics/overview.html", {**data, "chart": chart, "f": request.GET})


def _csv_safe(value):
    """CSV injection'dan himoya: =, +, -, @ bilan boshlangan matn Excel'da formula sifatida bajarilmasligi uchun."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@login_required
def overview_csv(request):
    if not request.user.can_teach:
        raise PermissionDenied
    f = _filters(request)
    data = services.overview(request.user, **f)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="talabalar_statistikasi.csv"'
    response.write("\ufeff")
    w = csv.writer(response)
    w.writerow([tr(x) for x in ("Talaba", "Kurs", "Yozilgan sana", "Boshlagan sana", "Oxirgi faoliyat", "Progress %", "O'rtacha ball %", "Davomiylik (kun)", "Jinsi", "Holat")])
    names = {"completed": tr("Yakunlagan"), "learning": tr("O'qimoqda"), "not_started": tr("Boshlamagan")}
    for r in data["rows"]:
        e = r["e"]
        fmt = lambda d: d.strftime("%Y-%m-%d") if d else ""
        w.writerow([_csv_safe(c) for c in (
            e.student.display_name, e.course.title, fmt(e.enrolled_at), fmt(e.started_at), fmt(e.last_activity_at),
            r["progress"], r["score"] if r["score"] is not None else "", r["days"] if r["days"] is not None else "",
            e.student.get_gender_display(), names[r["state"]])])
    return response


@login_required
def student_stats(request, slug, student_id=None):
    course = get_object_or_404(Course, slug=slug)
    user = request.user
    if student_id and user.can_teach:
        student = get_object_or_404(User, pk=student_id, role=User.Role.STUDENT)
        if not can_grade(user, course, student):
            raise PermissionDenied
    else:
        if not user.is_student or Enrollment.objects.filter(course=course, student=user).exclude(access="open").exists():
            raise PermissionDenied
        student = user
    stats = services.student_stats(student, course)
    if stats is None:
        raise PermissionDenied
    return render(request, "analytics/student_stats.html", {"course": course, "student": student, "s": stats, "can_open": student != user})


COURSE_TABS = ("talabalar", "osish", "qiyin", "fikrlar")


def _managed_course(request, slug):
    course = get_object_or_404(Course, slug=slug)
    if not course.can_manage(request.user):
        raise PermissionDenied
    return course


def _course_rows(request, course):
    """(hamma talabalar, filtrdan o'tganlari, bosqichdan boshqa filtrlardan o'tganlari)"""
    get = request.GET.get
    everyone = course_stats.student_rows(course, enrollments=visible_enrollments(request.user).filter(course=course))
    before_stage = course_stats.filter_rows(everyone, q=get("q", ""), gender=get("jins", ""), state=get("holat", ""), group=get("guruh", ""))
    rows = course_stats.sort_rows(course_stats.filter_rows(before_stage, stage=get("bosqich", "")), get("tartib", ""))
    return everyone, rows, before_stage


@login_required
def course_analytics(request, slug):
    """Kurs statistikasi: talabalar (kim qayerda), kompetensiyalar o'sishi va qiyin joylar."""
    course = _managed_course(request, slug)
    tab = request.GET.get("bolim")
    tab = tab if tab in COURSE_TABS else COURSE_TABS[0]
    query = request.GET.copy()
    for name in ("sahifa", "bolim"):
        query.pop(name, None)
    ctx = {"course": course, "tab": tab, "query": query.urlencode(), "f": request.GET}
    if tab == "fikrlar":
        reviews = services.reviews(visible_enrollments(request.user).filter(course=course))
        ctx.update(r=reviews, page=Paginator(reviews["rows"], 30).get_page(request.GET.get("sahifa")))
        return render(request, "analytics/course_analytics.html", ctx)
    if tab == "qiyin":
        data = services.dropoff(course, visible_enrollments(request.user).filter(course=course))
        ctx.update(d=data, chart={
            "quizzes": {"labels": [q["quiz"].title for q in data["quizzes"]], "values": [q["fail_rate"] for q in data["quizzes"]]},
            "funnel": {"labels": [f["topic"].title[:24] for f in data["funnel"]], "values": [f["percent"] for f in data["funnel"]]},
        })
        return render(request, "analytics/course_analytics.html", ctx)
    everyone, rows, before_stage = _course_rows(request, course)
    names, no_stage = course_stats.stage_names(course), query.copy()
    no_stage.pop("bosqich", None)
    ctx.update(all_students=len(everyone), total=course_stats.summary(rows), found=len(rows), stage_names=names,
               filtered=any(request.GET.get(k) for k in ("q", "jins", "holat", "bosqich", "guruh")),
               groups=sorted({r["e"].group for r in everyone if r["e"].group}, key=lambda g: (g.name, g.pk)))
    if tab == "osish":
        ctx.update(g=course_stats.group_growth(course, rows), has_pretest=course.pretest is not None)
    else:
        page = Paginator(rows, 50).get_page(request.GET.get("sahifa"))
        for r in page:
            r["stage_name"] = names.get(r["position"]["stage"], "")
        ctx.update(page=page, stages=course_stats.stage_counts(course, before_stage), stage_query=no_stage.urlencode())
    return render(request, "analytics/course_analytics.html", ctx)


@login_required
def course_csv(request, slug):
    """Kurs talabalari ro'yxati, sahifadagi filtr va tartib bilan."""
    course = _managed_course(request, slug)
    _, rows, _ = _course_rows(request, course)
    names = course_stats.stage_names(course)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{course.slug}-talabalar.csv"'
    response.write("\ufeff")
    w = csv.writer(response)
    w.writerow([tr(x) for x in ("Talaba", "Guruh", "Jinsi", "Bosqich", "Hozirgi joyi", "Tugatgan mavzulari", "Mavzular soni", "Progress %", "Kurs bali (100 dan)",
                                "Kirish testi %", "O'sish", "Yozilgan sana", "Oxirgi faoliyat")])
    blank = lambda v: "" if v is None else v
    fmt = lambda d: timezone.localtime(d).strftime("%Y-%m-%d") if d else ""
    for r in rows:
        e, step = r["e"], r["position"]["step"]
        w.writerow([_csv_safe(c) for c in (
            r["student"].display_name, e.group.name if e.group else "", r["student"].get_gender_display(), names.get(r["position"]["stage"], ""), step["item"].title if step else "",
            r["topics_done"], r["topics_total"], r["progress"], blank(r["score"]), blank(r["growth"]["pre"]), blank(r["growth"]["delta"]),
            fmt(e.enrolled_at), fmt(e.last_activity_at))])
    return response


# ------------------------------------------------------------------ Orqada qolayotgan talabalar
@login_required
def behind(request):
    """Haftalik xulosadagi ro'yxat, hozirgi holati bilan. Tanlangan talabalarga shu yerdan birdaniga yoziladi."""
    from courses.tasks import can_answer

    if not request.user.can_teach:
        raise PermissionDenied
    groups = behind_groups(request.user)
    for g in groups:
        for r in g["rows"]:
            r["reason_texts"] = [reason_text(x) for x in r["reasons"]]
            r["can_write"] = can_answer(request.user, g["course"], r["student"])
        g["can_write"] = any(r["can_write"] for r in g["rows"])
    return render(request, "analytics/behind.html", {"groups": groups, "total": count_students(groups), "can_write": any(g["can_write"] for g in groups)})


@login_required
@require_POST
def behind_message(request):
    """Xabar har bir talabaning shu kurs bo'yicha «Savol bering» chatiga boradi: talaba javobini ham o'sha yerda yozadi."""
    from community import chat
    from courses.tasks import can_answer

    if not request.user.can_teach:
        raise PermissionDenied
    body, ids = request.POST.get("matn", "").strip(), {int(i) for i in request.POST.getlist("talaba") if i.isdecimal()}
    if not ids or not body or len(body) > chat.MAX_LEN:
        messages.error(request, get_text("behind.pick_students") if not ids else get_text("behind.write_text") if not body
                       else get_text("talk_msg.xabar_belgidan_oshmasligi_kerak", chegara=chat.MAX_LEN))
        return redirect("analytics:behind")
    rows = (visible_enrollments(request.user).filter(pk__in=ids, course__in=Course.objects.managed_by(request.user), student__is_active=True)
            .select_related("course", "student").order_by("-last_activity_at", "pk"))
    sent, skipped = set(), 0
    for e in rows:
        if not can_answer(request.user, e.course, e.student):
            skipped += 1
        else:
            chat.send_message(chat.course_room(e.course, e.student), request.user, body)
            sent.add(e.student_id)
    if sent:
        messages.success(request, get_text("behind.sent", soni=len(sent), n=len(sent)))
    if skipped or not sent:
        messages.error(request, get_text("behind.not_allowed"))
    return redirect("analytics:behind")


@login_required
def growth(request, slug, student_id=None):
    """Eski manzil: o'sish endi talaba statistikasining ichida."""
    if student_id and request.user.can_teach:
        url = reverse("analytics:student_stats", args=[slug, student_id])
    else:
        url = reverse("analytics:student_stats_me", args=[slug])
    return redirect(url + "#osish")
