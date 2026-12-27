"""Sayt tili: o'zbekcha (standart) yoki ruscha. Tanlov cookie'da va foydalanuvchi hisobida saqlanadi."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.shortcuts import redirect
from django.utils import translation
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .texts import UZ

CODES = [code for code, _ in settings.LANGUAGES]
SESSION_KEY = "til"          # mehmon shu tashrifda o'zi tanlagan til


def _known(code):
    return code if code in CODES else ""


def request_language(request):
    """Brauzer tili hisobga olinmaydi: ko'p qurilmada u foydalanuvchi tanlamagan holda ruscha yoki inglizcha turadi."""
    user = request.user
    return (user.is_authenticated and _known(user.language)) or _known(request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)) or UZ


def user_language(user):
    """Foydalanuvchiga so'rovdan tashqarida yuboriladigan matn (bildirishnoma) tili."""
    return _known(getattr(user, "language", "")) or UZ


def language_middleware(get_response):
    def middleware(request):
        code = request_language(request)
        with translation.override(code):
            request.LANGUAGE_CODE = code
            response = get_response(request)
        response.headers.setdefault("Content-Language", code)
        patch_vary_headers(response, ("Cookie",))
        return response
    return middleware


@require_POST
def set_language(request):
    back = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        back = "/"
    response = redirect(back)
    code = _known(request.POST.get("til"))
    if code:
        if request.user.is_authenticated:
            get_user_model().objects.filter(pk=request.user.pk).update(language=code)
        else:
            request.session[SESSION_KEY] = code
        response.set_cookie(settings.LANGUAGE_COOKIE_NAME, code, max_age=365 * 24 * 3600, samesite="Lax", secure=request.is_secure())
    return response


@receiver(user_logged_in)
def keep_language(sender, request, user, **kwargs):
    """Mehmon tanlagan til kirgandan keyin ham saqlanadi. Boshqa odamdan qolgan cookie esa hisobdagi tilni almashtirmaydi."""
    code = _known(request.session.get(SESSION_KEY))
    if not code and not user.language:
        code = _known(request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME))
    if code and code != user.language:
        user.language = code
        get_user_model().objects.filter(pk=user.pk).update(language=code)
