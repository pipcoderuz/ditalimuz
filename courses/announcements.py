"""Kurs e'lonlari: butun kursga yoki bitta guruhga. Talaba o'qiydi, lekin javob yoza olmaydi.

E'lon kurs sahifasining tepasida belgilangan kungacha turadi, qo'ng'iroqcha va Telegram orqali ham boradi. Eskilari «E'lonlar» sahifasida qoladi.
Guruhlar o'qituvchilarga bo'lingan bo'lsa, o'qituvchi faqat o'z guruhiga yozadi (asosiy o'qituvchi va administrator — hammaga).
"""
from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import Truncator, format_lazy
from django.views.decorators.http import require_POST

from accounts.forms import DateInput, StyledMixin
from community.models import Notification
from community.notify import notify_many
from design.bilingual import lazy_field
from design.texts import get_text, lazy_text, tr

from .models import Announcement, Course, Enrollment

DAYS = 7          # tepada turish muddati, o'qituvchi o'zgartirmasa


# ------------------------------------------------------------------ Kim yozadi, kim ko'radi
def targets(user, course):
    """(butun kursga yoza oladimi, qaysi guruhlarga)."""
    if not course.can_manage(user):
        return False, course.groups.none()
    if course.can_own(user) or not course.groups_divided:
        return True, course.groups.all()
    return False, course.groups.filter(teachers=user)


def can_write(user, course):
    whole, groups = targets(user, course)
    return whole or groups.exists()


def can_change(user, item):
    return item.course.can_own(user) or (item.author_id == user.pk and item.course.can_manage(user))


def visible(course, user, enrollment=None):
    """enrollment — talabaning shu kursga (ochiq) yozilishi."""
    rows = course.announcements.select_related("course", "group", "author")
    if enrollment:
        return rows.filter(Q(group=None) | Q(group=enrollment.group_id)) if enrollment.group_id else rows.filter(group=None)
    if not course.can_manage(user):
        return rows.none()
    whole, groups = targets(user, course)
    return rows if whole else rows.filter(Q(group=None) | Q(group__in=groups))


def on_top(course, user, enrollment=None):
    """Kurs sahifasining tepasidagi e'lonlar, yangisi birinchi."""
    return list(visible(course, user, enrollment).on_top()[:3])


# ------------------------------------------------------------------ Yozish
class AnnouncementForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Announcement
        fields = ("group", "text", "until")
        labels = {"group": "Kimga"}
        widgets = {"text": forms.Textarea(attrs={"rows": 4, "placeholder": "Masalan: ertaga dars bo'lmaydi."}), "until": DateInput()}
        help_texts = {"until": "Bo'sh qoldirsangiz, o'chirmaguningizcha turadi."}

    def __init__(self, *args, course, user, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["group"]                     # bildirishnoma ketib bo'lgan: oluvchilar almashmaydi
            return
        whole, groups = targets(user, course)
        field = self.fields["group"]
        field.queryset, field.required = groups, not whole
        field.empty_label = tr("Butun kursga") if whole else tr("Guruhni tanlang")
        if not groups.exists():
            del self.fields["group"]
        self.initial["until"] = timezone.localdate() + timedelta(days=DAYS)

    def clean_until(self):
        until = self.cleaned_data["until"]
        if until and until < timezone.localdate() and "until" in self.changed_data:
            raise forms.ValidationError(tr("Bu kun o'tib ketgan."))
        return until


def announce(item):
    """Bildirishnoma va Telegram. Oluvchilar sonini qaytaradi."""
    rows = Enrollment.objects.current().filter(course=item.course, student__is_active=True).select_related("student")
    if item.group_id:
        rows = rows.filter(group=item.group_id)
    students = [e.student for e in rows]
    if item.course.is_published:                         # qoralama kursni talaba ocholmaydi
        notify_many(students, lazy_text("notice.elon", kurs=lazy_field(item.course), matn=Truncator(" ".join(item.text.split())).chars(150)),
                    item.get_absolute_url(), details=format_lazy("📢 {}\n\n{}", lazy_field(item.course), item.text))
    return len(students)


def _course(slug):
    return get_object_or_404(Course.objects.select_related("teacher"), slug=slug)


@login_required
def page(request, slug):
    """Kursning hamma e'loni. O'qituvchida tepasida yozish formasi ham bor."""
    course, user = _course(slug), request.user
    writes, enrollment = can_write(user, course), None
    if not course.can_manage(user):
        enrollment = Enrollment.objects.current().filter(course=course, student=user).first()
        if enrollment is None or not course.is_published:
            raise PermissionDenied
    if request.method == "POST" and not writes:
        raise PermissionDenied
    form = AnnouncementForm(request.POST or None, course=course, user=user, instance=Announcement(course=course, author=user)) if writes else None
    if request.method == "POST" and form.is_valid():
        n = announce(form.save())
        messages.success(request, tr("E'lon {soni} ta talabaga yuborildi.", soni=n, n=n) if course.is_published
                         else tr("E'lon saqlandi. Kurs qoralama, shuning uchun talabalarga xabar bormadi."))
        return redirect("courses:announcements", slug=course.slug)
    rows = Paginator(visible(course, user, enrollment), 20).get_page(request.GET.get("sahifa"))
    today = timezone.localdate()
    for item in rows:
        item.mine, item.shown = can_change(user, item), item.until is None or item.until >= today
    return render(request, "courses/announcements.html", {
        "course": course, "course_title": course.title, "tab": "view", "owner": course.can_own(user), "manage": course.can_manage(user), "form": form, "page": rows})


def _own(request, slug, pk):
    item = get_object_or_404(Announcement.objects.select_related("course__teacher"), pk=pk, course__slug=slug)
    if not can_change(request.user, item):
        raise PermissionDenied
    return item


@login_required
def edit(request, slug, pk):
    """Xatoni tuzatish. Bildirishnoma qayta yuborilmaydi."""
    item = _own(request, slug, pk)
    form = AnnouncementForm(request.POST or None, instance=item, course=item.course, user=request.user)
    if request.method == "POST" and form.is_valid():
        if "text" in form.changed_data:
            item.edited_at = timezone.now()
        form.save()
        messages.success(request, tr("E'lon saqlandi."))
        return redirect(item)
    return render(request, "form_page.html", {"form": form, "course": item.course, "title": tr("E'lonni tahrirlash"),
                                              "subtitle": tr("Talabalarga xabar qayta yuborilmaydi.")})


@login_required
@require_POST
def delete(request, slug, pk):
    item = _own(request, slug, pk)
    Notification.objects.filter(url=item.get_absolute_url(), is_read=False).delete()       # Telegram navbatidagisi ham birga ketadi
    item.delete()
    messages.info(request, get_text("elon.deleted"))
    return redirect("courses:announcements", slug=slug)
