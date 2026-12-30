"""Kurs talabalari va guruhlari: ro'yxat, guruhga o'tkazish, chiqarish va bloklash, kurs o'qituvchilari.

Kim qaysi talabani ko'rishi bu yerda emas, courses/access.py: visible_enrollments() da hal bo'ladi.
Guruhlar va o'qituvchilarni asosiy o'qituvchi yoki administrator belgilaydi; talabani o'zi ko'radigan istalgan o'qituvchi chiqaradi."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from accounts.permissions import teacher_required
from community.notify import notify, notify_many
from design.bilingual import lazy_field
from design.texts import get_text, lazy_text
from gamification import services as gamification

from .access import teachers_of, visible_enrollments
from .manage import back, get_managed
from .models import Course, Enrollment, StudentGroup
from .services import try_complete

Access = Enrollment.Access


# ------------------------------------------------------------------ Kursga qo'shish: o'zi yozilgan, havola bilan kelgan yoki ro'yxatdan
def admit(course, student, group=None, by=None):
    """Talabani kursga qo'shadi: "joined" — qo'shildi (yoki qaytdi), "already" — kursda edi, "blocked" — bloklangan, qo'shilmadi.

    by — qo'shgan o'qituvchi; bo'sh bo'lsa talabaning o'zi. O'qituvchi belgilagan guruhni talaba boshqa havola bilan o'zgartira olmaydi."""
    with transaction.atomic():
        row, created = Enrollment.objects.get_or_create(course=course, student=student, defaults={"group": group})
        if row.access == Access.BLOCKED:
            return "blocked"
        returned = not row.is_open
        if returned:                          # avvalgi ishlari va baholari o'z joyida
            row.set_access(Access.OPEN, by=by)
        if group and row.group_id != group.pk and (returned or by or row.group_id is None):
            row.group = group
            row.save(update_fields=["group"])
    if returned:
        try_complete(row)                     # chiqarilgan paytda oxirgi ishi baholangan bo'lishi mumkin
        gamification.check(student, course)
    return "joined" if created or returned else "already"


def join_course(request, course, group=None):
    """Talabaning o'zi kursga qo'shilishi («Kursga yozilish» yoki taklif havolasi)."""
    if course.end_date and timezone.localdate() > course.end_date:
        messages.warning(request, get_text("course_msg.bu_kurs_tugagan_yozilib_bolmaydi"))
        return redirect(course)
    result = admit(course, request.user, group)
    if result == "blocked":
        messages.warning(request, get_text("closed.blocked"))
        return redirect(course)
    if result == "joined":
        notify_many(teachers_of(course, request.user), lazy_text("notice.kursiga_yozildi", ism=request.user.display_name, kurs=lazy_field(course)), course.get_absolute_url())
        messages.success(request, get_text("course_msg.kursga_yozildingiz_avval_kirish_testini") if course.pretest else get_text("course_msg.kursga_yozildingiz"))
    return redirect("courses:learn", slug=course.slug)


def _course(request, slug, owner=False):
    course = get_managed(request, get_object_or_404(Course.objects.select_related("teacher"), slug=slug))
    if owner and not course.can_own(request.user):
        raise PermissionDenied
    return course


def _ids(values):
    return [int(v) for v in values if v.isdecimal()]


def _rows(request, course):
    return visible_enrollments(request.user, include_closed=True).filter(course=course).select_related("student", "group", "access_by")


def _picked(request, course):
    """Belgilangan talabalar. Ko'rish huquqi yo'qlari e'tiborsiz qoladi."""
    data = request.POST if request.method == "POST" else request.GET
    return _rows(request, course).filter(student__in=_ids(data.getlist("talaba"))).order_by("student__last_name", "student__username")


# ------------------------------------------------------------------ Talabalar
@teacher_required
def students(request, slug):
    course = _course(request, slug)
    rows = _rows(request, course)
    open_count, closed_count = rows.current().count(), rows.exclude(access=Access.OPEN).count()
    closed = request.GET.get("holat") == "yopiq"
    rows = rows.exclude(access=Access.OPEN) if closed else rows.current()
    group, q = request.GET.get("guruh", ""), request.GET.get("q", "").strip()
    if group.isdecimal():
        rows = rows.filter(group=int(group)) if int(group) else rows.filter(group=None)
    for part in q.split():
        rows = rows.filter(Q(student__first_name__icontains=part) | Q(student__last_name__icontains=part) | Q(student__username__icontains=part))
    return render(request, "courses/students.html", {
        "course": course, "course_title": course.title, "tab": "students", "owner": course.can_own(request.user),
        "rows": rows.order_by("student__last_name", "student__first_name", "student__username"), "groups": course.groups.all(),
        "closed": closed, "group": group, "q": q, "open_count": open_count, "closed_count": closed_count,
    })


@teacher_required
@require_POST
def students_group(request, slug):
    course = _course(request, slug, owner=True)
    raw = request.POST.get("guruh", "")
    picked = _picked(request, course)
    if not raw.isdecimal():
        messages.warning(request, get_text("people.pick_group"))
    elif not picked:
        messages.warning(request, get_text("people.pick_students"))
    else:
        group = get_object_or_404(StudentGroup, pk=raw, course=course) if int(raw) else None
        n = Enrollment.objects.filter(pk__in=[e.pk for e in picked]).update(group=group)
        messages.success(request, get_text("people.moved", soni=n, guruh=group.name) if group else get_text("people.ungrouped", soni=n))
    return back(request, _students_url(course))


@teacher_required
def students_close(request, slug):
    """Chiqarish yoki bloklash: avval sababi so'raladi (GET yoki ro'yxatdagi tugma), keyin bajariladi."""
    course = _course(request, slug)
    picked = [e for e in _picked(request, course) if e.is_open]
    if not picked:
        messages.warning(request, get_text("people.pick_students"))
        return redirect(_students_url(course))
    kind, reason, error = request.POST.get("tur", Access.REMOVED), " ".join(request.POST.get("sabab", "").split()), ""
    if request.method == "POST" and "tasdiq" in request.POST:
        limit = Enrollment._meta.get_field("access_reason").max_length
        if kind not in (Access.REMOVED, Access.BLOCKED):
            kind = Access.REMOVED
        elif not reason:
            error = get_text("people.reason_required")
        elif len(reason) > limit:
            error = get_text("people.reason_long", chegara=limit)
        else:
            with transaction.atomic():
                for e in picked:
                    e.set_access(kind, by=request.user, reason=reason)
            notify_many([e.student for e in picked], lazy_text(f"notice.{kind}", kurs=lazy_field(course), sabab=reason), course.get_absolute_url())
            messages.success(request, get_text(f"people.done_{kind}", soni=len(picked)))
            return redirect(_students_url(course))
    return render(request, "courses/students_close.html", {
        "course": course, "picked": picked, "kind": kind, "reason": reason, "error": error,
    }, status=400 if error else 200)


@teacher_required
@require_POST
def students_restore(request, slug):
    course = _course(request, slug)
    e = get_object_or_404(_rows(request, course), student=request.POST.get("bitta") or 0)
    if not e.is_open:
        e.set_access(Access.OPEN, by=request.user)
        notify(e.student, lazy_text("notice.restored", kurs=lazy_field(course)), course.get_absolute_url())
        try_complete(e)                       # chiqarilgan paytda oxirgi ishi baholangan bo'lishi mumkin
        gamification.check(e.student, course)
        messages.success(request, get_text("people.restored", ism=e.student.display_name))
    return back(request, _students_url(course))


def _students_url(course):
    return reverse("courses:students", args=[course.slug])


# ------------------------------------------------------------------ Guruhlar va o'qituvchilar
def _staff():
    return User.objects.filter(role__in=[User.Role.TEACHER, User.Role.ADMIN], is_active=True, approval_status=User.Approval.APPROVED)


@teacher_required
def groups(request, slug):
    course = _course(request, slug, owner=True)
    teachers = course.all_teachers()
    rows = [{"group": g, "teachers": {u.pk for u in g.teachers.all()}, "n": g.n}
            for g in course.groups.prefetch_related("teachers").annotate(n=Count("enrollments", filter=Q(enrollments__access=Access.OPEN)))]
    left = course.enrollments.current().exclude(pk__in=course.enrollments.in_staffed_groups().values("pk")).count() if course.groups_divided else 0
    return render(request, "courses/groups.html", {
        "course": course, "course_title": course.title, "tab": "groups", "owner": True, "rows": rows, "teachers": teachers,
        "others": _staff().exclude(pk=course.teacher_id).order_by("last_name", "username"), "co_ids": {u.pk for u in teachers}, "left": left,
        "loose": course.enrollments.current().filter(group=None).count(),
    })


@teacher_required
@require_POST
def teachers_save(request, slug):
    course = _course(request, slug, owner=True)
    before = set(course.co_teachers.values_list("pk", flat=True))
    # nofaol bo'lib qolgan o'qituvchi ro'yxatda ko'rinmaydi, shuning uchun u saqlashda olib tashlanadi
    chosen = list(_staff().filter(pk__in=_ids(request.POST.getlist("oqituvchi"))).exclude(pk=course.teacher_id))
    with transaction.atomic():
        course.co_teachers.set(chosen)
        course.groups_divided = request.POST.get("bolingan") == "1"
        course.save(update_fields=["groups_divided"])          # guruhlardan ketgan o'qituvchini ham olib tashlaydi
    notify_many([u for u in chosen if u.pk not in before], lazy_text("notice.co_teacher", kurs=lazy_field(course)), course.get_absolute_url())
    messages.success(request, get_text("people.teachers_saved"))
    return redirect("courses:groups", slug=course.slug)


@teacher_required
@require_POST
def group_save(request, slug, pk=None):
    course = _course(request, slug, owner=True)
    group = get_object_or_404(StudentGroup, pk=pk, course=course) if pk else StudentGroup(course=course)
    name = " ".join(request.POST.get("nomi", "").split())
    limit = StudentGroup._meta.get_field("name").max_length
    if not name:
        messages.warning(request, get_text("course_msg.avval_nomini_yozing"))
    elif len(name) > limit:
        messages.warning(request, get_text("course_msg.nomi_belgidan_oshmasligi_kerak", chegara=limit))
    elif name.casefold() in {n.casefold() for n in course.groups.exclude(pk=pk).values_list("name", flat=True)}:
        messages.warning(request, get_text("people.group_exists", guruh=name))
    else:
        group.name = name
        group.save()
        allowed = {u.pk for u in course.all_teachers()}
        if len(allowed) > 1:                  # o'qituvchi bitta bo'lsa tanlov ko'rsatilmaydi
            group.teachers.set(allowed & set(_ids(request.POST.getlist("oqituvchi"))))
        messages.success(request, get_text("people.group_saved", guruh=name))
    return redirect("courses:groups", slug=course.slug)


@teacher_required
@require_POST
def group_delete(request, slug, pk):
    course = _course(request, slug, owner=True)
    group = get_object_or_404(StudentGroup, pk=pk, course=course)
    group.delete()
    messages.info(request, get_text("people.group_deleted", guruh=group.name))
    return redirect("courses:groups", slug=course.slug)
