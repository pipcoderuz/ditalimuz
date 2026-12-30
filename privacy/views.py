"""Maxfiylik sahifasi, hisobni o'chirish so'rovi va ularning boshqaruvi."""
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from accounts.permissions import admin_required, role_required
from community.notify import notify, notify_many
from courses.models import Certificate, Course
from design.texts import RU, get_text, language, lazy_text, tr
from ops import guard

from .deletion import fulfil
from .draft import RU as DRAFT_RU
from .draft import UZ as DRAFT_UZ
from .forms import DeleteAccountForm, PolicyForm, RejectForm, blanks
from .models import DeletionRequest, Policy

PENDING = DeletionRequest.Status.PENDING


def policy_page(request):
    """Hammaga ochiq. Administrator nashr qilmaguncha faqat unga qoralama ko'rinadi (?qoralama=1 — yangi matnni ko'rib olish)."""
    admin = request.user.is_authenticated and request.user.is_platform_admin
    policy = Policy.current()
    if admin and (policy is None or request.GET.get("qoralama")):
        policy = Policy.draft() or policy or Policy(text_uz=DRAFT_UZ, text_ru=DRAFT_RU)
    if policy is None:
        raise Http404
    return render(request, "privacy/policy.html", {"policy": policy, "text": policy.text_ru if language() == RU else policy.text_uz, "uz": language() != RU})


# ------------------------------------------------------------------ Foydalanuvchi: hisobimni o'chirish
@role_required(User.Role.STUDENT, User.Role.TEACHER)
def delete_account(request):
    open_request = DeletionRequest.objects.filter(user=request.user, status=PENDING).first()
    form = DeleteAccountForm(request.POST or None)
    if request.method == "POST" and open_request is None and form.is_valid():
        if not guard.allow("hisob-ochirish", request.user.pk, 10):
            form.add_error("password", get_text("erase.too_many"))
        elif not request.user.check_password(form.cleaned_data["password"]):
            form.add_error("password", get_text("erase.wrong_password"))
        else:
            try:
                with transaction.atomic():
                    DeletionRequest.objects.create(user=request.user, reason=form.cleaned_data["reason"].strip())
            except IntegrityError:                       # tugma ikki marta bosilgan
                return redirect("privacy:delete_account")
            notify_many(User.objects.filter(role=User.Role.ADMIN, is_active=True),
                        lazy_text("notice.erase_request", ism=request.user.display_name, login=request.user.username), reverse("privacy:requests"))
            messages.success(request, get_text("erase.sent"))
            return redirect("privacy:delete_account")
    last = None if open_request else DeletionRequest.objects.filter(user=request.user, status=DeletionRequest.Status.REJECTED).first()
    return render(request, "privacy/delete_account.html", {"form": form, "open_request": open_request, "last": last, "policy_on": Policy.current() is not None})


@role_required(User.Role.STUDENT, User.Role.TEACHER)
@require_POST
def cancel_request(request):
    if DeletionRequest.objects.filter(user=request.user, status=PENDING).update(status=DeletionRequest.Status.CANCELLED, handled_at=timezone.now(), reason=""):
        messages.success(request, get_text("erase.cancelled"))
    return redirect("accounts:profile")


# ------------------------------------------------------------------ Boshqaruv
@admin_required
def policy_edit(request):
    current, draft = Policy.current(), Policy.draft()
    start = draft or Policy(text_uz=current.text_uz if current else DRAFT_UZ, text_ru=current.text_ru if current else DRAFT_RU)
    form = PolicyForm(request.POST or None, instance=start)
    if request.method == "POST" and form.is_valid():
        policy = form.save(commit=False)
        left = blanks(policy.text_uz, policy.text_ru)
        publish = "publish" in request.POST
        if publish and not left:
            policy.published_at, policy.published_by = timezone.now(), request.user
        policy.save()
        if publish and left:
            messages.error(request, tr("Qoralama saqlandi, lekin nashr qilinmadi. Avval shu joylarni to'ldiring: {joylar}", joylar=", ".join(left[:6])))
        elif publish:
            messages.success(request, tr("Matn nashr qilindi. Endi u saytning pastida turadi va ro'yxatdan o'tishda rozilik so'raladi."))
        else:
            messages.success(request, tr("Qoralama saqlandi. Tashrifchilarga hali ko'rinmaydi."))
        return redirect("privacy:policy_edit")
    return render(request, "privacy/policy_edit.html", {"form": form, "current": current, "draft": draft, "left": blanks(start.text_uz, start.text_ru)})


@admin_required
def requests(request):
    rows = list(DeletionRequest.objects.filter(status=PENDING, user__isnull=False).select_related("user").order_by("created_at"))
    for row in rows:
        row.courses = Course.objects.filter(teacher=row.user).count()
        row.works = row.user.submissions.count() + row.user.attempts.count() + row.user.open_answers.count()
        row.certificates = Certificate.objects.filter(enrollment__student=row.user).count()
    return render(request, "privacy/requests.html", {
        "rows": rows, "done": DeletionRequest.objects.exclude(status=PENDING).select_related("user", "handled_by").order_by("-handled_at")[:20]})


@admin_required
@require_POST
def request_action(request, pk, action):
    with transaction.atomic():
        row = get_object_or_404(DeletionRequest.objects.select_for_update(), pk=pk)
        if row.status != PENDING or row.user is None:                    # foydalanuvchi bekor qilgan yoki boshqa admin ulgurgan
            messages.info(request, tr("Bu so'rov allaqachon yopilgan."))
        elif row.user.is_platform_admin:
            messages.error(request, tr("Administrator hisobi bu yerdan o'chirilmaydi."))
        elif action == "delete":
            name = row.user.display_name
            fulfil(row, request.user)
            messages.success(request, tr("{ism} tizimdan o'chirildi.", ism=name))
        elif action == "reject":
            form = RejectForm(request.POST)
            if not form.is_valid():
                messages.error(request, form.error())
            else:
                row.status, row.answer = DeletionRequest.Status.REJECTED, form.cleaned_data["answer"]
                row.handled_at, row.handled_by = timezone.now(), request.user
                row.save()
                notify(row.user, lazy_text("notice.erase_rejected", sabab=row.answer), reverse("privacy:delete_account"))
                messages.success(request, tr("So'rov rad etildi, foydalanuvchiga xabar ketdi."))
        else:
            messages.error(request, tr("Noma'lum amal."))
    return redirect("privacy:requests")
