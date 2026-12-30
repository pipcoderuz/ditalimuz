from datetime import timedelta

from django.contrib.auth import logout
from django.db.models import Q
from django.utils import timezone

from .models import User


def mark_seen(user, every=timedelta(seconds=30)):
    """Oxirgi faollik vaqti. Bazaga ko'pi bilan har `every` da bir marta yoziladi."""
    now = timezone.now()
    if user.last_seen is None or now - user.last_seen >= every:
        User.objects.filter(Q(last_seen=None) | Q(last_seen__lt=now), pk=user.pk).update(last_seen=now)
        user.last_seen = now


class ApprovalMiddleware:
    """Tasdiqlanmagan (yoki rad etilgan) foydalanuvchi sessiyasini darhol tugatadi."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated and user.approval_status != "approved":
            logout(request)
        elif user.is_authenticated:
            mark_seen(user)
        return self.get_response(request)
