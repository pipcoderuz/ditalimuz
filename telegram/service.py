"""Telegram xabarlari: kimga, qaysi turi va qachon. TELEGRAM_BOT_TOKEN berilmaguncha hammasi o'chiq.

Sayt Telegram'ga o'zi ulanmaydi: community/notify.py xabarni navbatga (TelegramMessage) yozadi, uni alohida xizmat yuboradi
(telegram/worker.py). Shuning uchun Telegram ishlamay qolsa ham sahifalar sekinlashmaydi.
"""
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db.models import Max
from django.utils import timezone, translation

from design.language import user_language

from .models import TelegramLink, TelegramMessage

# {tur: (yozuv kaliti, kimlarga taklif qilinadi)}
KINDS = {
    "grade": ("telegram.kind_grade", ("student",)),
    "reminder": ("telegram.kind_reminder", ("student",)),
    "work": ("telegram.kind_work", ("teacher", "admin")),
    "weekly": ("telegram.kind_weekly", ("teacher", "admin")),
    "chat": ("telegram.kind_chat", ("student", "teacher", "admin")),
    "news": ("telegram.kind_news", ("student", "teacher", "admin")),
}
DELAY = timedelta(seconds=30)            # saytda turgan odam bildirishnomani shu orada ochsa, Telegram'ga ham borib o'tirmaydi
CHAT_DELAY = timedelta(seconds=60)
CHAT_PAUSE = timedelta(minutes=10)       # bitta suhbatdan Telegram'ga shundan tez-tez yozilmaydi


def enabled():
    return bool(settings.TELEGRAM_BOT_TOKEN)


def kinds_for(user):
    return [kind for kind, (_, roles) in KINDS.items() if user.role in roles]


def _links(user_ids, kind):
    if not enabled():
        return {}
    rows = TelegramLink.objects.filter(user__in=user_ids, user__is_active=True, user__approval_status="approved")
    return {link.user_id: link for link in rows if kind not in link.muted}


def queue(notifications, kind, text=""):
    """Bildirishnomalarni Telegram ulagan egalariga ham yuborish uchun navbatga qo'yadi. text — Telegram'dagi to'liqroq matn."""
    links = _links([n.user_id for n in notifications], kind)
    after = timezone.now() + DELAY
    rows = []
    for n in notifications:
        if n.user_id in links:
            with translation.override(user_language(n.user)):
                rows.append(TelegramMessage(link=links[n.user_id], kind=kind, notification=n, text=str(text), send_after=after))
    TelegramMessage.objects.bulk_create(rows)


def _queue_talk(link, *, same, **fields):
    """Chat: suhbatdan navbatda bitta xabar turadi, keyingisi oldingisidan CHAT_PAUSE o'tib boradi."""
    earlier = TelegramMessage.objects.filter(link=link, kind="chat", **same)
    if earlier.filter(sent_at=None).update(**fields):
        return
    last = earlier.aggregate(last=Max("sent_at"))["last"]
    now = timezone.now()
    TelegramMessage.objects.create(link=link, kind="chat", send_after=max(now + CHAT_DELAY, last + CHAT_PAUSE) if last else now + CHAT_DELAY, **fields)


def queue_chat(notifications):
    """Kurs va topshiriq chati. Matn yuborish paytida bildirishnomadan olinadi: unda har doim oxirgi xabar turadi."""
    links = _links([n.user_id for n in notifications], "chat")
    for n in notifications:
        if n.user_id in links:
            _queue_talk(links[n.user_id], same={"notification__url": n.url}, notification=n)


def queue_support(users, message, text, path):
    """«Biz bilan aloqa»: unda qo'ng'iroqcha bildirishnomasi yo'q, o'qilgani suhbatning o'zidan bilinadi."""
    for link in _links([u.pk for u in users], "chat").values():
        _queue_talk(link, same={"chat_message__room": message.room_id}, chat_message=message, text=text, path=path)


def absolute(path):
    """Saytdagi sahifaning to'liq manzili. Sayt manzili ochiq internetniki bo'lmasa — bo'sh: Telegram bunday tugmani qabul qilmaydi."""
    base = settings.SITE_URL.rstrip("/")
    return base + path if path.startswith("/") and "." in (urlsplit(base).hostname or "") else ""
