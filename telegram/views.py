from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required
from design.texts import get_text

from . import service
from .models import TelegramBot, TelegramCode, TelegramLink, TelegramMessage


def _my_link(user):
    return TelegramLink.objects.filter(user=user).first()


@login_required
def settings_page(request):
    """Har kim o'zining Telegram'ini ulaydi va qaysi xabarlar kelishini tanlaydi."""
    if not service.enabled():
        raise Http404
    link = _my_link(request.user)
    kinds = service.kinds_for(request.user)
    if request.method == "POST":
        if link:
            link.muted = [k for k in kinds if k not in request.POST.getlist("tur")]
            link.save(update_fields=["muted"])
            messages.success(request, get_text("telegram.saved"))
        return redirect("telegram:settings")
    bot = TelegramBot.get()
    return render(request, "telegram/settings.html", {
        "link": link, "bot": bot,
        "connect_url": f"https://t.me/{bot.username}?start={TelegramCode.for_user(request.user)}" if not link and bot.is_running else "",
        "kinds": [{"key": k, "label": get_text(service.KINDS[k][0]), "on": not link or k not in link.muted} for k in kinds],
    })


@login_required
def status(request):
    """Ulash sahifasi bot javobini kutib turadi va o'zi yangilanadi."""
    return JsonResponse({"linked": service.enabled() and _my_link(request.user) is not None})


@login_required
@require_POST
def disconnect(request):
    TelegramLink.objects.filter(user=request.user).delete()
    messages.success(request, get_text("telegram.disconnected"))
    return redirect("telegram:settings" if service.enabled() else "accounts:profile")


@admin_required
def panel(request):
    """Boshqaruv: bot ulanganmi, ishlayaptimi va uni qanday yoqish kerak."""
    week = timezone.now() - timedelta(days=7)
    return render(request, "telegram/panel.html", {
        "enabled": service.enabled(), "bot": TelegramBot.get(), "links": TelegramLink.objects.count(),
        "n": TelegramMessage.objects.aggregate(sent=Count("pk", filter=Q(sent_at__gte=week)),
                                               waiting=Count("pk", filter=Q(sent_at=None, send_after__lte=timezone.now()))),
    })
