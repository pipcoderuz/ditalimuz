from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required
from design.texts import get_text, tr

from . import backup, emails
from .files import exposed_files, private_ready
from .models import BackupRun, SiteError

BACKUP_LATE = timedelta(days=2)


def email_confirm(request, token):
    if emails.confirm_by_token(token):
        messages.success(request, get_text("account_msg.email_confirmed"))
    else:
        messages.error(request, get_text("account_msg.email_link_expired"))
    return redirect("accounts:profile" if request.user.is_authenticated else "accounts:login")


@login_required
@require_POST
def email_resend(request):
    if emails.send_confirmation(request, request.user):
        messages.success(request, get_text("account_msg.email_link_sent", email=request.user.email))
    else:
        messages.error(request, get_text("account_msg.email_not_sent"))
    return redirect("accounts:profile")


def last_backup():
    """Oxirgi muvaffaqiyatli nusxa vaqti. Papkaga ham qaraladi: saytni yangilash paytidagi nusxa bazaga yozilmagan bo'lishi mumkin."""
    times = [backup.taken_at(p) for p in backup.all_backups()[:1]]
    times += BackupRun.objects.filter(ok=True).values_list("finished_at", flat=True)[:1]
    return max(times, default=None)


@admin_required
def server(request):
    """Server holati: zaxira nusxa, himoya va serverda chiqqan xatolar."""
    last, good = BackupRun.objects.first(), last_backup()
    exposed = next(exposed_files(), None)
    checks = [
        {"ok": good is not None and timezone.now() - good < BACKUP_LATE, "title": tr("Zaxira nusxa"),
         "text": tr("Oxirgisi: {vaqt}", vaqt=date_format(timezone.localtime(good), "d.m.Y H:i")) if good else tr("Hali biror marta olinmagan. Serverda deploy/yangilash.sh ishga tushsa, har kuni o'zi olinadi."),
         "error": last.error if last and not last.ok else ""},
        {"ok": exposed is None and private_ready(), "title": tr("Talaba ishlari va dars fayllari"),
         "text": tr("Faqat ruxsati bor odamga beriladi.") if exposed is None else tr("Eski fayllar hali ochiq papkada. Serverda bajaring: python manage.py move_private_files"),
         "error": "" if private_ready() else tr("private_media papkasiga yozib bo'lmayapti, yangi fayllar ham ochiq papkaga tushyapti.")},
        {"ok": settings.EMAIL_READY, "title": tr("Pochta"),
         "text": tr("Sozlangan.") if settings.EMAIL_READY else tr("Sozlanmagan: parolni tiklash va emailni tasdiqlash xatlari ketmaydi. .env faylida EMAIL_HOST, EMAIL_HOST_USER va EMAIL_HOST_PASSWORD ni to'ldiring."),
         "error": ""},
        {"ok": not settings.DEBUG, "title": tr("Ishchi rejim"),
         "text": tr("DEBUG o'chirilgan.") if not settings.DEBUG else tr("DEBUG yoqilgan: xato chiqsa, tashrifchiga saytning ichki ma'lumotlari ko'rinadi. .env faylida DEBUG=False qiling."),
         "error": ""},
    ]
    return render(request, "ops/server.html", {
        "checks": checks, "errors": SiteError.objects.filter(is_open=True).select_related("user")[:50],
        "backups": [backup.taken_at(p) for p in backup.all_backups()[:15]], "backup_dir": settings.BACKUP_DIR,
    })


@admin_required
@require_POST
def error_close(request, pk):
    """pk=0 — hammasi. Xato qaytarilsa, o'zi yana ochiladi."""
    rows = SiteError.objects.filter(is_open=True)
    if pk:
        rows = rows.filter(pk=get_object_or_404(SiteError, pk=pk).pk)
    rows.update(is_open=False)
    messages.success(request, tr("Xato yopildi. Qaytarilsa, yana xabar keladi."))
    return redirect("ops:server")
