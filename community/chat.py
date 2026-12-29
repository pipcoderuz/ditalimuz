"""Chat mantig'i: kim kimga yoza oladi (admin belgilagan javobgarlar), xonalar, xabar yuborish, real-time tarqatish."""
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Exists, F, Max, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlatformSettings, User
from accounts.richtext import excerpt
from courses.models import Course, Enrollment, Topic
from design.texts import get_text

from . import support
from .models import ChatAttachment, ChatMessage, ChatReadState, ChatRoom, Notification
from .notify import notify_chat

MAX_LEN = 2000
MAX_CODE_LEN = 50_000       # «kod» deb belgilangan xabar
MAX_FILES = 10


# ------------------------------------------------------------------ Kim kimga yozadi
def responders(course, student=None):
    """Chat javobgarlari. Guruhlar o'qituvchilarga bo'lingan bo'lsa — talabaning guruhi o'qituvchilari. Aks holda admin belgilagan
    foydalanuvchilar; bo'sh bo'lsa — kurs o'qituvchilari; ular ham bo'lmasa — adminlar."""
    if student is not None and course.groups_divided:
        row = Enrollment.objects.filter(course=course, student=student, group__isnull=False).select_related("group").first()
        if row and (own := row.group.active_teachers()):
            return own
    chosen = list(course.chat_responders.filter(is_active=True))
    if chosen:
        return chosen
    if teachers := course.general_teachers():
        return teachers
    return list(User.objects.filter(role=User.Role.ADMIN, is_active=True))


def responder_course_ids(user):
    qs = Course.objects.filter(Q(chat_responders=user) | Q(chat_responders__isnull=True, pk__in=Course.objects.generally_taught_by(user)))
    return set(qs.values_list("id", flat=True))


def is_responder(user, course, student=None):
    """student berilmasa — kursdagi biror talabaga javob beradimi."""
    if not user.is_authenticated:
        return False
    if any(r.id == user.id for r in responders(course, student)):
        return True
    return student is None and course.groups_divided and user.can_teach and course.groups.filter(teachers=user).exists()


def answered_enrollments(user):
    """responders() ning ro'yxat uchun ko'rinishi: foydalanuvchi chatiga javob beradigan talabalarning yozilishlari."""
    return Enrollment.objects.filter(
        Q(pk__in=Enrollment.objects.in_groups_of(user).values("pk"))
        | Q(course__in=responder_course_ids(user)) & ~Q(pk__in=Enrollment.objects.in_staffed_groups().values("pk")))


def _answered_rooms_q(user):
    def member(rows):
        return Exists(rows.filter(course=OuterRef("course"), student=OuterRef("student")))

    return Q(kind__in=[ChatRoom.Kind.COURSE, ChatRoom.Kind.ITEM]) & (
        Q(member(Enrollment.objects.in_groups_of(user)))
        | Q(course_id__in=responder_course_ids(user)) & ~Q(member(Enrollment.objects.in_staffed_groups())))


def answered_rooms(user):
    """Foydalanuvchi javob beradigan kurs va topshiriq xonalari (administrator hammasini ko'radi)."""
    return ChatRoom.objects.all() if user.is_platform_admin else ChatRoom.objects.filter(_answered_rooms_q(user))


def _shut_out(student_id, course_id):
    """Talaba kursdan chiqarilgan yoki bloklangan."""
    return Enrollment.objects.filter(student=student_id, course=course_id).exclude(access=Enrollment.Access.OPEN).exists()


def chat_enabled():
    return PlatformSettings.get().chat_enabled


def can_message(a, b):
    """Shaxsiy yozishish: administrator hamma bilan; talaba — o'zi yozilgan kurslarning javobgarlari bilan."""
    if a.pk == b.pk or not (a.is_active and b.is_active) or not chat_enabled():
        return False
    if a.is_platform_admin or b.is_platform_admin:
        return True
    student, other = (a, b) if a.is_student else (b, a)
    if not student.is_student or not other.can_teach:
        return False
    return answered_enrollments(other).current().filter(student=student).exists()


def can_access_room(user, room):
    if user.is_authenticated and room.kind == ChatRoom.Kind.SUPPORT:       # chat o'chiq bo'lsa ham o'qiladi, yozishni support.denial() tekshiradi
        return user.is_platform_admin or user.id == room.student_id
    if not user.is_authenticated or not chat_enabled():
        return False
    if user.is_platform_admin:
        return True
    if room.kind == ChatRoom.Kind.DIRECT:
        return user.id in (room.user_a_id, room.user_b_id)
    if user.id == room.student_id:
        return not _shut_out(user.id, room.course_id)
    return is_responder(user, room.course, room.student)


def participant_ids(room):
    if room.kind == ChatRoom.Kind.DIRECT:
        return {room.user_a_id, room.user_b_id}
    if room.kind == ChatRoom.Kind.SUPPORT:
        return {room.student_id, *support.admins().values_list("id", flat=True)}
    student = set() if _shut_out(room.student_id, room.course_id) else {room.student_id}
    return student | {r.id for r in responders(room.course, room.student)}


def participant_rooms(user):
    """Foydalanuvchi ishtirokchi bo'lgan xonalar, «Biz bilan aloqa»siz (admin hammasini ko'ra oladi, lekin ishtirokchi emas)."""
    closed = Enrollment.objects.filter(student=user).exclude(access=Enrollment.Access.OPEN)
    q = Q(user_a=user) | Q(user_b=user) | Q(student=user) & ~Q(course__in=closed.values("course"))
    if user.can_teach:
        q |= _answered_rooms_q(user)
    return ChatRoom.objects.filter(q).exclude(kind=ChatRoom.Kind.SUPPORT).distinct()


# ------------------------------------------------------------------ Xonalar
def direct_room(a, b):
    lo, hi = sorted([a, b], key=lambda u: u.pk)
    room, _ = ChatRoom.objects.get_or_create(kind=ChatRoom.Kind.DIRECT, user_a=lo, user_b=hi)
    return room


def course_room(course, student):
    """«Savol bering»: talabaning butun kurs uchun bitta chati."""
    room, _ = ChatRoom.objects.get_or_create(kind=ChatRoom.Kind.COURSE, course=course, student=student)
    return room


def course_rooms(course, viewer):
    """Javobgar uchun kursdagi savol-javob chatlari: [(xona, o'qilmaganlar soni)], avval o'qilmagani, keyin yangisi."""
    rooms = list(answered_rooms(viewer).filter(kind=ChatRoom.Kind.COURSE, course=course, messages__isnull=False)
                 .annotate(last=Max("messages__id")).select_related("student").order_by("-last"))
    unread = unread_by_room(viewer, rooms)
    return sorted(((r, unread.get(r.id, 0)) for r in rooms), key=lambda x: not x[1])


ITEM_FIELDS = {"quiz": "quiz", "assignment": "assignment", "question": "open_question"}


def item_room(kind, item, student):
    """Mavzudagi bitta topshiriq (test / topshiriq / ochiq savol) bo'yicha talabaning alohida chati."""
    room, _ = ChatRoom.objects.get_or_create(
        kind=ChatRoom.Kind.ITEM, student=student, **{ITEM_FIELDS[kind]: item}, defaults={"topic": item.topic, "course": item.course}
    )
    return room


def room_title(room, viewer):
    if room.kind == ChatRoom.Kind.DIRECT:
        other = room.user_b if room.user_a_id == viewer.id else room.user_a
        return other.display_name
    who = room.student.display_name if viewer.id != room.student_id else get_text("talk_msg.responders")
    if room.kind == ChatRoom.Kind.ITEM:
        item = room.item
        return f"{who} · {excerpt(item.text, 8) if room.open_question_id else item.title}"
    return f"{who} · {room.course.title}"


def room_url(room):
    """Bildirishnomadagi manzil. Har xonaniki alohida: shu bilan o'qilmagan bildirishnoma topiladi."""
    return reverse("community:open_room", args=[room.id])


def lesson_url(room, student):
    """Talaba shu xonada mavzu sahifasining o'zida yozishadigan manzil; mavzu yo'q yoki talabaga yopiq bo'lsa — None."""
    from courses.access import CourseState

    if room.kind == ChatRoom.Kind.ITEM:
        topic, anchor = room.topic, f"topshiriq-{room.item_key}/chat"
    elif room.kind == ChatRoom.Kind.COURSE:       # kurs chati bitta: oxirgi marta qaysi mavzudan yozilgan bo'lsa, o'sha mavzu
        last = room.messages.filter(topic__isnull=False).select_related("topic__module__course").order_by("-id").first()
        topic, anchor = last.topic if last else None, "savol-chati"
    else:
        return None
    if topic is None or not room.course.is_published:
        return None
    state = CourseState(student, room.course)
    return f"{topic.get_absolute_url()}#{anchor}" if state.enrolled and state.topic_access(topic) else None


# ------------------------------------------------------------------ O'qilganlik
def mark_read(user, room):
    last = room.messages.order_by("-id").values_list("id", flat=True).first() or 0
    state, _ = ChatReadState.objects.get_or_create(room=room, user=user)
    if state.last_message_id < last:
        state.last_message_id = last
        state.save(update_fields=["last_message_id"])
    if room.kind != ChatRoom.Kind.SUPPORT:
        Notification.objects.filter(user=user, url=room_url(room), is_read=False).update(is_read=True)
    elif user.pk != room.student_id:
        support.mark_staff_read(room, last)


def unread_by_room(user, rooms):
    """{xona_id: o'qilmagan xabarlar soni} — ko'p xona uchun bitta so'rovda (nol bo'lganlari kirmaydi)."""
    read_upto = Coalesce(
        Subquery(ChatReadState.objects.filter(room=OuterRef("room_id"), user=user).values("last_message_id")[:1]), Value(0)
    )
    rows = (
        ChatMessage.objects.filter(room__in=rooms).exclude(sender=user).annotate(read_upto=read_upto)
        .filter(id__gt=F("read_upto")).order_by().values("room_id").annotate(n=Count("id"))
    )
    return {r["room_id"]: r["n"] for r in rows}


def room_unread(user, room):
    state = ChatReadState.objects.filter(room=room, user=user).first()
    return room.messages.exclude(sender=user).filter(id__gt=state.last_message_id if state else 0).count()


# ------------------------------------------------------------------ Xabarlar
def file_data(attachment):
    return {"name": attachment.name, "size": attachment.size, "url": attachment.get_absolute_url(), "image": bool(attachment.image_type)}


def preview(msg):
    """Xabarning ro'yxat va bildirishnomadagi qisqa ko'rinishi."""
    names = ", ".join(a.name for a in msg.attachments.all())
    return " ".join(x for x in (f"📎 {names}" if names else "", msg.body) if x)


def serialize(msg):
    local = timezone.localtime(msg.created_at)
    return {
        "id": msg.id, "room": msg.room_id, "sender_id": msg.sender_id, "sender_name": msg.sender.display_name,
        "sender_role": msg.sender.role,
        "sender_label": "" if msg.sender.is_student else msg.sender.get_role_display(), "body": msg.body, "code": msg.is_code,
        "files": [file_data(a) for a in msg.attachments.all()],
        "topic": {"id": msg.topic_id, "title": msg.topic.title, "url": msg.topic.get_absolute_url()} if msg.topic_id else None,
        "work": bool(msg.submission_id), "recorded": getattr(msg, "recorded", False),
        "time": local.strftime("%H:%M"), "date": local.strftime("%d.%m.%Y"),
    }


def push_user(user_id, payload):
    """Foydalanuvchining ochiq sahifalariga real-time hodisa yuboradi (bildirishnoma, yangi xabar belgisi)."""
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        async_to_sync(layer.group_send)(f"user_{user_id}", {"type": "user.push", "payload": payload})
    except Exception:  # real-time yetkazilmasa ham asosiy amal buzilmasin
        pass


def _check(body, files, is_code):
    if not body and not files:
        raise ValidationError(get_text("talk_msg.xabar_bosh_bolishi_mumkin_emas"))
    limit = MAX_CODE_LEN if is_code else MAX_LEN
    if len(body) > limit:
        raise ValidationError(get_text("talk_msg.xabar_belgidan_oshmasligi_kerak", chegara=limit))
    if len(files) > MAX_FILES:
        raise ValidationError(get_text("talk_msg.fayllar_soni", chegara=MAX_FILES))
    for f in files:
        if f.size > settings.MAX_ZIP_MB * 1024 * 1024:
            raise ValidationError(f"{f.name}: " + get_text("course_msg.fayl_hajmi_mb_dan_oshmasligi", chegara=settings.MAX_ZIP_MB))


def send_message(room, sender, body, *, files=(), is_code=False, topic_id=None):
    """Xabarni (matn, kod, fayllar) saqlaydi va real-time tarqatadi (WebSocket va HTTP yo'li uchun umumiy).

    Topshiriq chatida talaba yuborgan fayl va kod uning ishi hisoblanadi (assessments/chat_work.py)."""
    from assessments.chat_work import record_work

    if not can_access_room(sender, room):
        raise PermissionDenied(get_text("talk_msg.bu_chatga_yozish_huquqingiz_yoq"))
    is_support = room.kind == ChatRoom.Kind.SUPPORT
    if is_support and (reason := support.denial(sender)):
        raise PermissionDenied(reason)
    body = (body or "").replace("\r\n", "\n")
    body = body.strip("\n").rstrip() if is_code and body.strip() else body.strip()      # koddagi birinchi qator chekinishi qoladi
    files = list(files)
    _check(body, files, is_code)
    topic = None
    if topic_id and room.kind == ChatRoom.Kind.COURSE:
        topic = Topic.objects.filter(pk=topic_id, module__course=room.course_id).first()
    with transaction.atomic():
        msg = ChatMessage.objects.create(room=room, sender=sender, body=body, is_code=is_code and bool(body), topic=topic)
        for f in files:
            ChatAttachment.objects.create(message=msg, file=f, name=f.name[-255:], size=f.size)
        record_work(msg)
        if is_support:
            support.on_message(msg)
    mark_read(sender, room)
    others = participant_ids(room) - {sender.id}
    # Bildirishnoma xabardan oldin yoziladi: xonasi ochiq turgan odamda u darhol o'qilgan bo'ladi
    bells = set() if is_support else notify_chat(User.objects.filter(pk__in=others), msg)
    data = serialize(msg)
    layer = get_channel_layer()
    if layer is not None:
        try:
            async_to_sync(layer.group_send)(f"chat_{room.id}", {"type": "chat.message", "message": data})
        except Exception:
            pass
    if is_support:
        support.announce(msg)
        return msg
    for uid in others:
        push_user(uid, {"kind": "chat", "room": room.id, "sender": sender.display_name, "preview": preview(msg)[:90],
                        "url": room_url(room), "item": room.item_key, "course": room.course_id, "bell": uid in bells})
    return msg
