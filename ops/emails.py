"""Emailni tasdiqlash va takroriy emailni rad etish.

Tasdiqlanmagan email kirishga xalaqit bermaydi: sayt faqat eslatadi. Pochta (EMAIL_HOST) sozlanmagan bo'lsa, xat ham, eslatma ham yo'q.
"""
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

from design.texts import tr

from .guard import allow
from .models import ConfirmedEmail

log = logging.getLogger(__name__)
SALT, MAX_AGE = "email-tasdiq", 3 * 24 * 3600


def is_confirmed(user):
    row = ConfirmedEmail.objects.filter(user=user).first()
    return bool(row and user.email and row.email.casefold() == user.email.casefold())


def confirm(user):
    if user.email:
        ConfirmedEmail.objects.update_or_create(user=user, defaults={"email": user.email})


def needs_confirming(user):
    return bool(settings.EMAIL_READY and user.is_authenticated and user.email and not is_confirmed(user))


def email_taken(email, exclude=None):
    """Shu email boshqa hisobda bormi. Avvaldan takrorlangan emaillarga tegilmaydi, faqat yangisi rad etiladi."""
    return bool(email) and get_user_model().objects.filter(email__iexact=email.strip()).exclude(pk=exclude and exclude.pk).exists()


def send_confirmation(request, user):
    """Xat ketgan bo'lsa True. Pochtadagi nosozlik ro'yxatdan o'tishni yoki profilni saqlashni to'xtatmaydi."""
    if not needs_confirming(user) or not allow("email-tasdiq", user.pk, 5):
        return False
    token = signing.dumps([user.pk, user.email], salt=SALT)
    link = request.build_absolute_uri(reverse("ops:email_confirm", args=[token]))
    try:
        send_mail("di-talim.uz: " + tr("emailni tasdiqlang"), render_to_string("ops/email_confirm.txt", {"person": user, "link": link}), None, [user.email])
    except Exception:
        log.exception("Tasdiqlash xati yuborilmadi")
        return False
    return True


def confirm_by_token(token):
    """Havoladagi foydalanuvchi; havola yaroqsiz, eskirgan yoki email almashgan bo'lsa None."""
    try:
        pk, email = signing.loads(token, salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature:
        return None
    user = get_user_model().objects.filter(pk=pk, email=email, is_active=True).first()
    if user:
        confirm(user)
    return user
