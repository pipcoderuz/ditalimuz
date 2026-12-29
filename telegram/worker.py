"""Telegram xizmati bajaradigan ishlar: botga yozilganlarni o'qish va navbatdagi xabarlarni yuborish (manage.py run_telegram).

Bot yangiliklarni o'zi so'rab turadi (getUpdates), shuning uchun serverga tashqaridan ulanish (webhook) ham, sertifikat ham kerak emas.
"""
import logging
import time
from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone, translation

from community.models import ChatReadState, SupportChat
from design.language import user_language
from design.texts import RU, UZ, get_text

from . import api, service
from .models import CODE_LIFE, TelegramBot, TelegramCode, TelegramLink, TelegramMessage

log = logging.getLogger(__name__)
EXPIRES = timedelta(hours=24)            # shuncha vaqt yuborib bo'lmagan xabar eskirgan
KEEP = timedelta(days=30)
MAX_ATTEMPTS = 6
BATCH = 25                               # Telegram bir soniyada jami 30 tagacha, bitta odamga 1 ta xabarga ruxsat beradi


def connect():
    """Tokenni tekshiradi va bot nomini saqlaydi: sahifadagi ulash havolasi shu nom bilan tuziladi."""
    me = api.call("getMe")
    bot = TelegramBot.get()
    # Boshqa bot tokeni qo'yildi: yangiliklar sanog'i ham boshqa
    TelegramBot.objects.filter(pk=1).update(username=me["username"], error="", seen_at=timezone.now(),
                                            offset=bot.offset if bot.username == me["username"] else 0)


def failed(error):
    TelegramBot.get()
    TelegramBot.objects.filter(pk=1).update(error=str(error)[:300])


# ------------------------------------------------------------------ Botga yozilganlar
def poll(timeout=3):
    """Yangiliklarni o'qiydi. timeout — yangilik bo'lmasa, Telegram javobni necha soniya ushlab turadi."""
    offset = TelegramBot.get().offset
    updates = api.call("getUpdates", {"offset": offset, "timeout": timeout, "allowed_updates": ["message", "my_chat_member"]}, wait=timeout + 15)
    for update in updates:
        try:
            with transaction.atomic():
                handle(update)
        except Exception:                # bitta xato xabar qolganlarini to'xtatmasin
            log.exception("Telegram: yangilikni o'qib bo'lmadi")
        offset = update["update_id"] + 1
    TelegramBot.objects.filter(pk=1).update(offset=offset, seen_at=timezone.now(), error="")


def handle(update):
    if member := update.get("my_chat_member"):
        if member["new_chat_member"]["status"] in ("kicked", "left"):                # foydalanuvchi botni blokladi
            TelegramLink.objects.filter(chat_id=member["chat"]["id"]).delete()
        return
    message = update.get("message") or {}
    if message.get("chat", {}).get("type") != "private":                              # guruhda shaxsiy baholar chiqmasin
        return
    chat_id, words = message["chat"]["id"], (message.get("text") or "").split()
    command = words[0].split("@")[0].lower() if words else ""
    if command == "/start" and len(words) > 1:
        return _start(chat_id, words[1], message["chat"])
    mine = TelegramLink.objects.filter(chat_id=chat_id).select_related("user").order_by("pk")
    first = mine.first()
    if command == "/stop":
        mine.delete()
        return _reply(chat_id, "telegram.bot_stopped", first and first.user)
    _reply(chat_id, "telegram.bot_help" if first else "telegram.bot_hello", first and first.user, path=reverse("telegram:settings"))


def _start(chat_id, code, chat):
    row = TelegramCode.objects.filter(code=code, created_at__gt=timezone.now() - CODE_LIFE).select_related("user").first()
    if row is None or not row.user.is_active or row.user.approval_status != "approved":
        return _reply(chat_id, "telegram.bot_bad_code", None, path=reverse("telegram:settings"))
    name = f"@{chat['username']}" if chat.get("username") else " ".join(filter(None, (chat.get("first_name"), chat.get("last_name"))))
    TelegramLink.objects.update_or_create(user=row.user, defaults={"chat_id": chat_id, "name": name[:150], "linked_at": timezone.now()})
    row.delete()
    _reply(chat_id, "telegram.bot_linked", row.user, path=reverse("telegram:settings"), ism=row.user.display_name, login=row.user.username)


def _reply(chat_id, key, user, path="", **values):
    """Botning javobi. Saytdagi hisobi noma'lum odamga ikkala tilda yoziladi."""
    texts = []
    for lang in [user_language(user)] if user else [UZ, RU]:
        with translation.override(lang):
            texts.append(get_text(key, **values))
            button = get_text("telegram.open_site")
    try:
        api.send(chat_id, "\n\n".join(texts), service.absolute(path), button)
    except api.TelegramError as e:
        log.warning("Telegram: javob ketmadi (%s)", e)


# ------------------------------------------------------------------ Navbat
def _already_read(m):
    if m.notification_id:
        return m.notification.is_read
    if m.chat_message_id:
        room = m.chat_message.room_id
        if m.link.user_id == m.chat_message.room.student_id:
            return ChatReadState.objects.filter(room=room, user=m.link.user_id, last_message_id__gte=m.chat_message_id).exists()
        return SupportChat.objects.filter(room=room, staff_read_id__gte=m.chat_message_id).exists()
    return False


def deliver():
    """Navbatdagi xabarlarning bir qismini yuboradi. Telegram kutishni so'rasa, necha soniya kutish kerakligini qaytaradi."""
    now, last_chat = timezone.now(), {}
    waiting = TelegramMessage.objects.filter(sent_at=None, send_after__lte=now)
    waiting.filter(created_at__lt=now - EXPIRES).delete()
    for m in waiting.select_related("link__user", "notification", "chat_message__room")[:BATCH]:
        user, chat_id = m.link.user, m.link.chat_id
        if m.kind in m.link.muted or not user.is_active or user.approval_status != "approved" or _already_read(m):
            m.delete()
            continue
        if time.monotonic() - last_chat.get(chat_id, -9) < 1:                       # shu odamga keyingi aylanishda
            continue
        path = reverse("community:notification_open", args=[m.notification_id]) if m.notification_id else m.path
        with translation.override(user_language(user)):
            button = get_text("telegram.open_site")
        try:
            api.send(chat_id, m.text or m.notification.text, service.absolute(path), button)
        except api.TelegramError as e:
            if e.code == 429:
                return max(e.retry_after, 1)
            if e.code == 403 or e.code == 400 and "chat not found" in e.text.lower():  # bot bloklangan yoki Telegram hisobi o'chirilgan
                TelegramLink.objects.filter(chat_id=chat_id).delete()
                continue
            log.warning("Telegram: xabar %s ketmadi (%s)", m.pk, e)
            if e.code == 0 or e.code >= 500:                                          # Telegram ishlamayapti: qolganlari ham ketmaydi
                TelegramMessage.objects.filter(pk=m.pk).update(send_after=now + timedelta(minutes=1))
                return 0
            if m.attempts + 1 >= MAX_ATTEMPTS:
                m.delete()
            else:
                TelegramMessage.objects.filter(pk=m.pk).update(attempts=m.attempts + 1, send_after=now + timedelta(minutes=2 ** m.attempts))
            continue
        last_chat[chat_id] = time.monotonic()
        TelegramMessage.objects.filter(pk=m.pk).update(sent_at=timezone.now())
        time.sleep(0.04)
    return 0


def clean_up():
    TelegramMessage.objects.filter(sent_at__lt=timezone.now() - KEEP).delete()
    TelegramCode.objects.filter(created_at__lt=timezone.now() - CODE_LIFE).delete()
