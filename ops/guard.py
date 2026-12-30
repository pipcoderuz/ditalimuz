"""Noto'g'ri parol urinishlariga chegara.

* Bitta login, bitta manzil (IP): 5 ta xatodan keyin 1 daqiqa, keyingi xatolarda 5 va 15 daqiqa kutiladi.
* Bitta manzil, istalgan loginlar: 15 daqiqada 60 ta xato. Bir sinf bitta internetdan kirishi mumkin, shuning uchun chegara baland.
Hisobning o'zi hech qachon bloklanmaydi: begona odam boshqa manzildan urinib, egasining kirishini to'sib qo'ya olmaydi.
"""
import hashlib
import ipaddress
from datetime import timedelta
from math import ceil

from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.db import transaction
from django.db.models import Q
from django.dispatch import receiver
from django.utils import timezone

from .models import LoginGuard

FREE_TRIES = 5
WAITS = (1, 5, 15)                 # daqiqa
FORGET = timedelta(hours=1)        # shuncha vaqt jim tursa, hisob boshidan
IP_TRIES, IP_WINDOW = 60, timedelta(minutes=15)

# Cloudflare manzillari (https://www.cloudflare.com/ips/): so'rov shulardan kelsa, haqiqiy manzil CF-Connecting-IP da
CLOUDFLARE = [ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20",
    "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32")]


def _ip(value):
    try:
        return ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None


def client_ip(request):
    """Tashrifchining manzili yoki "" (bilib bo'lmasa). Sarlavhani tashrifchining o'zi ham yozishi mumkin, shuning uchun
    X-Forwarded-For ga faqat so'rov shu serverdagi nginx'dan kelganda va faqat nginx qo'shgan oxirgi qiymatiga ishoniladi."""
    ip = _ip(request.META.get("REMOTE_ADDR"))
    if ip is None or ip.is_loopback:
        ip = _ip(request.META.get("HTTP_X_FORWARDED_FOR", "").rsplit(",", 1)[-1]) or _ip(request.META.get("HTTP_X_REAL_IP"))
    if ip and any(ip in net for net in CLOUDFLARE if net.version == ip.version):
        ip = _ip(request.META.get("HTTP_CF_CONNECTING_IP")) or ip
    return "" if ip is None or ip.is_loopback else str(ip)


def _key(*parts):
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _keys(request, username):
    """(login+manzil, manzil). Manzil noma'lum bo'lsa ikkinchisi yo'q: aks holda butun sayt birga to'silib qolardi."""
    ip = client_ip(request) if request else ""
    return _key("login", (username or "").strip().casefold(), ip), _key("ip", ip) if ip else None


def _fail(key, tries, window, waits):
    now = timezone.now()
    with transaction.atomic():
        LoginGuard.objects.get_or_create(key=key, defaults={"last_failure": now})
        row = LoginGuard.objects.select_for_update().get(key=key)
        if now - row.last_failure > window:
            row.failures = 0
        row.failures += 1
        row.last_failure = now
        if row.failures >= tries:
            row.blocked_until = now + timedelta(minutes=waits[min(row.failures - tries, len(waits) - 1)])
        row.save()


def minutes_left(request, username):
    """Necha daqiqadan keyin urinib ko'rsa bo'ladi; 0 — hozir ham mumkin."""
    keys = [k for k in _keys(request, username) if k]
    until = LoginGuard.objects.filter(key__in=keys, blocked_until__gt=timezone.now()).order_by("-blocked_until").values_list("blocked_until", flat=True).first()
    return ceil((until - timezone.now()).total_seconds() / 60) if until else 0


def allow(action, who, times, window=timedelta(hours=1)):
    """Bir amalga (masalan, xat yuborishga) `window` ichida `times` martagacha ruxsat beradi."""
    key, now = _key(action, str(who).casefold()), timezone.now()
    with transaction.atomic():
        LoginGuard.objects.get_or_create(key=key, defaults={"last_failure": now})
        row = LoginGuard.objects.select_for_update().get(key=key)
        if now - row.last_failure > window:                      # last_failure — oynaning boshi
            row.failures, row.last_failure = 0, now
        if row.failures >= times:
            return False
        row.failures += 1
        row.save()
        return True


@receiver(user_login_failed)
def count_failure(sender, credentials, request=None, **kwargs):
    if request is None:                                          # buyruqlar va testlardagi to'g'ridan-to'g'ri tekshiruv
        return
    by_login, by_ip = _keys(request, credentials.get("username"))
    _fail(by_login, FREE_TRIES, FORGET, WAITS)
    if by_ip:
        _fail(by_ip, IP_TRIES, IP_WINDOW, (15,))
    LoginGuard.objects.filter(Q(blocked_until=None) | Q(blocked_until__lt=timezone.now()), last_failure__lt=timezone.now() - timedelta(days=1)).delete()


@receiver(user_logged_in)
def forget_failures(sender, request, user, **kwargs):
    if request is not None:
        LoginGuard.objects.filter(key=_keys(request, user.get_username())[0]).delete()
