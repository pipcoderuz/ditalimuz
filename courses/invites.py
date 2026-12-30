"""Talaba qo'shish: kursni yopiq qilish, taklif havolasi va QR kod, ro'yxatni fayldan yuklash.

Sahifani asosiy o'qituvchi va administrator ochadi: talabani guruhga o'tkazish ham shularda (courses/people.py).
Havola ochiq kursda ham ishlaydi: talaba undan kirsa, darhol kerakli guruhga tushadi.
"""
import base64
import json

import segno
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.forms import StyledMixin
from accounts.permissions import teacher_required
from design.texts import get_text, tr

from . import roster
from .models import CourseInvite, Enrollment, StudentGroup, _invite_token
from .people import _course, join_course

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class RosterForm(StyledMixin, forms.Form):
    file = forms.FileField(label="Fayl", widget=forms.FileInput(attrs={"accept": ".xlsx,.csv"}), help_text="Excel (.xlsx) yoki .csv.")
    group = forms.ModelChoiceField(label="Guruhi yozilmagan talabalar", queryset=StudentGroup.objects.none(), required=False)

    def __init__(self, *args, course, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["group"].queryset = course.groups.all()
        self.fields["group"].empty_label = get_text("people.no_group")
        if not course.groups.exists():
            del self.fields["group"]


# ------------------------------------------------------------------ O'qituvchi sahifasi
def _page(request, course, form=None):
    found = {i.group_id: i for i in course.invites.all()}
    rows = [{"group": g, "invite": found.get(g and g.pk)} for g in [None, *course.groups.all()]]
    for row in rows:
        if row["invite"]:
            row["url"] = request.build_absolute_uri(row["invite"].get_absolute_url())
            code = segno.make(row["url"], error="m", micro=False)
            row["qr"] = mark_safe(code.svg_inline(border=2, omitsize=True, dark="#1f2937", light="#fff"))
            row["png"] = code.png_data_uri(scale=16, border=2)
    return render(request, "courses/invites.html", {
        "course": course, "course_title": course.title, "tab": "students", "owner": True, "rows": rows,
        "form": form or RosterForm(course=course)}, status=400 if form and form.errors else 200)


@teacher_required
def invites(request, slug):
    return _page(request, _course(request, slug, owner=True))


@teacher_required
@require_POST
def invite_only(request, slug):
    course = _course(request, slug, owner=True)
    course.invite_only = request.POST.get("holat") == "yopiq"
    course.save(update_fields=["invite_only"])
    messages.success(request, tr("Endi kursga faqat taklif bilan qo'shiladi. Katalogda ko'rinmaydi.") if course.invite_only
                     else tr("Endi kurs hammaga ochiq, istagan talaba yoziladi."))
    return redirect("courses:invites", slug=course.slug)


@teacher_required
@require_POST
def invite_action(request, slug):
    """amal: ochish (havola yaratish), yangilash (eski havola ishlamay qoladi) yoki ochirish."""
    course = _course(request, slug, owner=True)
    raw, action = request.POST.get("guruh", ""), request.POST.get("amal")
    group = get_object_or_404(StudentGroup, pk=raw if raw.isdecimal() else 0, course=course) if raw else None
    if action == "ochirish":
        course.invites.filter(group=group).delete()
        messages.info(request, tr("Havola o'chirildi. U bilan endi hech kim qo'shila olmaydi."))
    elif action == "yangilash":
        course.invites.filter(group=group).update(token=_invite_token(), created_at=timezone.now())
        messages.success(request, tr("Yangi havola tayyor. Eskisi endi ishlamaydi."))
    else:
        try:
            with transaction.atomic():
                CourseInvite.objects.get_or_create(course=course, group=group)
        except IntegrityError:                  # tugma ikki marta bosildi: havola bor
            pass
    return redirect("courses:invites", slug=course.slug)


# ------------------------------------------------------------------ Ro'yxatni fayldan yuklash
def _summary(rows):
    counts = {s: sum(r["state"] == s for r in rows) for s in ("new", "existing", "returned", "moved", "already", "error")}
    return {**counts, "old": len(rows) - counts["new"] - counts["error"], "todo": len(rows) - counts["already"] - counts["error"]}


def _check_page(request, course, rows, group):
    plain = [{"n": r["n"], **{f: r[f] for f in roster.FIELDS}} for r in rows]
    return render(request, "courses/roster_check.html", {
        "course": course, "rows": rows, "sum": _summary(rows), "data": json.dumps(plain, ensure_ascii=False), "group": group,
        "new_groups": sorted({r["group_name"] for r in rows if r["group_new"] and r["state"] != "error"})})


@teacher_required
def roster_check(request, slug):
    """Faylni o'qib, har bir talaba bilan nima bo'lishini ko'rsatadi. Hali hech narsa o'zgarmaydi."""
    course = _course(request, slug, owner=True)
    if request.method != "POST":
        return redirect("courses:invites", slug=course.slug)
    form = RosterForm(request.POST, request.FILES, course=course)
    if form.is_valid():
        try:
            rows = roster.read(form.cleaned_data["file"])
        except ValidationError as e:
            form.add_error("file", e)
        else:
            group = form.cleaned_data.get("group")
            return _check_page(request, course, roster.check(course, rows, group), group)
    return _page(request, course, form)


@teacher_required
@never_cache
def roster_add(request, slug):
    """Tasdiqlash. Yangi parollar faqat shu javobda bor, shuning uchun boshqa sahifaga yo'naltirilmaydi."""
    course = _course(request, slug, owner=True)
    if request.method != "POST":
        return redirect("courses:invites", slug=course.slug)
    raw = request.POST.get("guruh", "")
    group = course.groups.filter(pk=raw).first() if raw.isdecimal() else None
    try:
        rows = roster.clean(json.loads(request.POST.get("royxat", "")))
    except (ValueError, RecursionError):
        messages.error(request, tr("Ro'yxat buzilgan. Faylni qaytadan yuklang."))
        return redirect("courses:invites", slug=course.slug)
    except ValidationError as e:
        messages.error(request, " ".join(e.messages))
        return redirect("courses:invites", slug=course.slug)
    rows = roster.check(course, rows, group)
    try:
        roster.add(course, rows, by=request.user)
    except IntegrityError:                      # shu orada shunday login yoki guruh paydo bo'ldi
        messages.error(request, tr("Ro'yxat shu orada o'zgargan. Qaytadan ko'rib chiqing."))
        return _check_page(request, course, roster.check(course, rows, group), group)
    fresh = [r for r in rows if r["password"]]
    book = f"data:{XLSX};base64,{base64.b64encode(roster.passwords(rows)).decode()}" if fresh else ""
    return render(request, "courses/roster_done.html", {"course": course, "sum": _summary(rows), "fresh": fresh, "book": book,
                                                        "errors": [r for r in rows if r["state"] == "error"]})


@teacher_required
def roster_sample(request):
    return HttpResponse(roster.sample(), content_type=XLSX, headers={"Content-Disposition": 'attachment; filename="talabalar-namuna.xlsx"'})


# ------------------------------------------------------------------ Talaba: havola ochilganda
@never_cache
def join(request, token):
    """Mehmon avval kiradi yoki ro'yxatdan o'tadi va shu sahifaga qaytadi. Kursga POST bilan qo'shiladi: havolani oldindan ochib ko'radigan dasturlar qo'shib qo'ymasin."""
    invite = CourseInvite.objects.select_related("course__teacher", "group").filter(token=token).first()
    course, user = invite and invite.course, request.user
    if invite is None or not course.is_published:
        return render(request, "courses/join.html", {"course": None, "draft": invite is not None}, status=404 if invite is None else 200)
    member = Enrollment.objects.filter(course=course, student=user).select_related("group").first() if user.is_authenticated and user.is_student else None
    if request.method == "POST" and user.is_authenticated and user.is_student:
        return join_course(request, course, invite.group)
    if member and member.is_open and (member.group_id or not invite.group_id):
        return redirect("courses:learn", slug=course.slug)
    response = render(request, "courses/join.html", {
        "course": course, "group": invite.group, "member": member, "here": request.path, "manage": course.can_manage(user), "today": timezone.localdate()})
    response["X-Robots-Tag"] = "noindex"
    return response
