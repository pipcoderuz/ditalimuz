"""«Biz bilan aloqa»: foydalanuvchi istalgan masalada sayt administratorlari bilan yozishadigan real-time chat.

Har foydalanuvchining bitta suhbati bor (ChatRoom kind=support, holati SupportChat da), unga hamma administrator javob bera oladi.
Xabar, fayl va WebSocket umumiy (community/chat.py), bu yerda — faqat shu chatga xos qoidalar:

  * O'qilgan va javob berilgan holat adminlar uchun umumiy.
  * Suhbat yopiladi: admin yopsa yoki sozlangan muddat jim tursa. Javobsiz savol o'zi yopilmaydi. Yangi xabar suhbatni qayta ochadi.
  * Foydalanuvchi yozolmaydi: chat o'chirilgan (qo'lda yoki belgilangan vaqtda o'zi) yoki u bloklangan bo'lsa. Administrator har doim yoza oladi.
  * Muddatlar so'rov paytida tekshiriladi — fonda ishlaydigan dastur kerak emas.
"""
from datetime import timedelta

from django.db.models import Case, F, IntegerField, Q, Value, When
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlatformSettings, User
from design.texts import get_text
from telegram import service as telegram

from .models import ChatRoom, SupportChat


def admins():
    return User.objects.filter(role=User.Role.ADMIN, is_active=True)


def room_for(user):
    room, _ = ChatRoom.objects.get_or_create(kind=ChatRoom.Kind.SUPPORT, student=user)
    SupportChat.objects.get_or_create(room=room)
    return room


def desk_url(user_id):
    return f"{reverse('community:support')}?suhbat={user_id}"


# ------------------------------------------------------------------ Yoqilgan, yopilgan, bloklangan
def is_open():
    s = PlatformSettings.get()
    return s.chat_enabled and s.support_enabled and (s.support_off_at is None or s.support_off_at > timezone.now())


def closed_q():
    q, hours = Q(closed_at__isnull=False), PlatformSettings.get().support_idle_hours
    if hours:
        q |= Q(waiting=False, last_message_at__lt=timezone.now() - timedelta(hours=hours))
    return q


def blocked_q():
    return Q(blocked_at__isnull=False) & (Q(blocked_until=None) | Q(blocked_until__gt=timezone.now()))


def is_closed(state):
    return SupportChat.objects.filter(closed_q(), pk=state.pk).exists()


def denial(user):
    """Nega yozib bo'lmasligi (foydalanuvchi tilida); yozish mumkin bo'lsa — bo'sh."""
    if user.is_platform_admin:
        return ""
    if not is_open():
        return get_text("support.off")
    state = SupportChat.objects.filter(room__kind=ChatRoom.Kind.SUPPORT, room__student=user).first()
    if state is None or not state.is_blocked:
        return ""
    text = get_text("support.blocked")
    if state.blocked_until:
        text += " " + get_text("support.blocked_until", vaqt=timezone.localtime(state.blocked_until).strftime("%d.%m.%Y %H:%M"))
    if state.block_reason:
        text += " " + get_text("support.blocked_reason", sabab=state.block_reason)
    return text


# ------------------------------------------------------------------ Xabar kelganda
def on_message(msg):
    mine = msg.sender_id == msg.room.student_id
    SupportChat.objects.filter(room=msg.room).update(
        waiting=mine, last_message_at=msg.created_at, closed_at=None, **({"last_user_message_id": msg.pk} if mine else {}))


def mark_staff_read(room, last_id):
    SupportChat.objects.filter(room=room, staff_read_id__lt=last_id).update(staff_read_id=last_id)


def unread_count(user):
    """Menyudagi son: administratorda — o'qilmagan suhbatlar, boshqalarda — o'qilmagan javoblar."""
    if user.is_platform_admin:
        return SupportChat.objects.filter(last_user_message_id__gt=F("staff_read_id")).count()
    from .chat import room_unread

    room = ChatRoom.objects.filter(kind=ChatRoom.Kind.SUPPORT, student=user).first()
    return room_unread(user, room) if room else 0


def announce(msg):
    """Ochiq sahifalarga: foydalanuvchi yozsa — hamma adminga xabar, admin yozsa — foydalanuvchiga xabar, qolgan adminlar ro'yxati yangilanadi."""
    from .chat import preview, push_user

    room, staff = msg.room, list(admins())
    if msg.sender_id == room.student_id:
        to, url = staff, desk_url(room.student_id)
    else:
        to, url = [room.student], reverse("community:support")
        refresh(room, staff)
    if to:
        data = {"kind": "chat", "support": True, "room": room.pk, "sender": msg.sender.display_name, "preview": preview(msg)[:90], "url": url,
                "unread": unread_count(to[0])}
        for user in to:
            push_user(user.pk, data)
        # Telegram matni har kimning o'z tilida emas, bir xil: unda faqat ism va xabarning o'zi bor
        telegram.queue_support(to, msg, f"💬 {msg.sender.display_name}: {preview(msg)[:255]}", url)


def refresh(room, users=None):
    """Suhbat holati o'zgardi: ochiq sahifalar bildirishnomasiz yangilanadi."""
    from .chat import push_user

    for user in [room.student, *admins()] if users is None else users:
        push_user(user.pk, {"kind": "support", "room": room.pk})


# ------------------------------------------------------------------ Admin amallari
def close(room):
    SupportChat.objects.filter(room=room).update(closed_at=timezone.now(), waiting=False, staff_read_id=F("last_user_message_id"))
    refresh(room)


def block(room, by, hours=0, reason=""):
    """hours=0 — muddatsiz."""
    now = timezone.now()
    SupportChat.objects.filter(room=room).update(blocked_at=now, blocked_until=now + timedelta(hours=hours) if hours else None,
                                                 blocked_by=by, block_reason=reason[:300])
    refresh(room)


def unblock(room):
    SupportChat.objects.filter(room=room).update(blocked_at=None, blocked_until=None, blocked_by=None, block_reason="")
    refresh(room)


# ------------------------------------------------------------------ Ro'yxat
def conversations():
    """Yozishilgan suhbatlar: avval o'qilmagani, keyin javob kutayotgani, keyin yangisi."""
    rank = Case(When(last_user_message_id__gt=F("staff_read_id"), then=Value(0)), When(waiting=True, then=Value(1)), default=Value(2),
                output_field=IntegerField())
    return SupportChat.objects.filter(last_message_at__isnull=False).annotate(rank=rank).select_related("room__student").order_by("rank", "-last_message_at")
