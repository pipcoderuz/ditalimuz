"""Sayt ichidagi bildirishnomalar: bazaga yoziladi va foydalanuvchining ochiq sahifasiga real-time yuboriladi.

Telegram ulaganlarga u yerga ham boradi. kind — xabar turi (telegram/service.py: KINDS), foydalanuvchi keraksiz turini o'chirib qo'yadi."""
from django.utils import timezone, translation

from accounts.richtext import excerpt
from design.language import user_language
from design.texts import lazy_text
from telegram import service as telegram

from .models import Notification


def _push(user_id, text, url):
    from .chat import push_user

    push_user(user_id, {"kind": "notification", "text": text, "url": url})


def _in_language(user, text):
    """lazy_text(...) oluvchining tilida matnga aylanadi: xabarni boshqa tildagi odam keltirib chiqargan bo'lishi mumkin."""
    with translation.override(user_language(user)):
        return str(text)[:255]


def notify(user, text, url="", kind="news", details=""):
    """details — Telegram'dagi to'liqroq matn (berilmasa, bildirishnomaning o'zi)."""
    if user is None:
        return None
    n = Notification.objects.create(user=user, text=_in_language(user, text), url=url)
    _push(user.id, n.text, url)
    telegram.queue([n], kind, details)
    return n


def notify_many(users, text, url="", kind="news", details=""):
    users = list(users)
    rows = Notification.objects.bulk_create([Notification(user=u, text=_in_language(u, text), url=url) for u in users])
    for n in rows:
        _push(n.user_id, n.text, url)
    telegram.queue(rows, kind, details)


def notify_chat(users, msg):
    """Kurs va topshiriq chatidagi yangi xabar. Bitta suhbatdan o'qilmagan bildirishnoma bitta bo'ladi: keyingi xabar uni yangilaydi.

    Qo'ng'iroqchasida yangi bildirishnoma paydo bo'lganlarning id'larini qaytaradi."""
    from .chat import preview, room_url

    room, url, item = msg.room, room_url(msg.room), msg.room.item
    place = "" if room.course_id is None else (excerpt(item.text, 8) if room.open_question_id else item.title) if item else room.course.title
    text = lazy_text("notice.chat_place" if place else "notice.chat", ism=msg.sender.display_name, joy=place, xabar=preview(msg))
    new, bells = set(), []
    for user in users:
        fields = {"text": _in_language(user, text), "created_at": timezone.now()}
        unread = Notification.objects.filter(user=user, url=url, is_read=False)
        if unread.update(**fields):
            bells.append(unread.first())
        else:
            bells.append(Notification.objects.create(user=user, url=url, text=fields["text"]))
            new.add(user.pk)
    telegram.queue_chat([b for b in bells if b])          # None: xona shu orada o'qilib qoldi
    return new
