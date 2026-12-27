"""Sayt ichidagi bildirishnomalar: bazaga yoziladi va foydalanuvchining ochiq sahifasiga real-time yuboriladi."""
from django.utils import translation

from design.language import user_language

from .models import Notification


def _push(user_id, text, url):
    from .chat import push_user

    push_user(user_id, {"kind": "notification", "text": text, "url": url})


def _in_language(user, text):
    """lazy_text(...) oluvchining tilida matnga aylanadi: xabarni boshqa tildagi odam keltirib chiqargan bo'lishi mumkin."""
    with translation.override(user_language(user)):
        return str(text)[:255]


def notify(user, text, url=""):
    if user is None:
        return None
    n = Notification.objects.create(user=user, text=_in_language(user, text), url=url)
    _push(user.id, n.text, url)
    return n


def notify_many(users, text, url=""):
    users = list(users)
    rows = Notification.objects.bulk_create([Notification(user=u, text=_in_language(u, text), url=url) for u in users])
    for n in rows:
        _push(n.user_id, n.text, url)
