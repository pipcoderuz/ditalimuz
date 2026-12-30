from collections import defaultdict

from django.db import migrations
from django.db.models import F, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce


def _read_upto(ids, unread):
    """Eng eski o'qilmagan xabargacha o'qilgan hisoblanadi: birorta yangi xabar ko'zdan qochmaydi."""
    return min(unread) - 1 if unread else max(ids)


def move(apps, schema_editor):
    """Administrator bilan shaxsiy yozishmalar «Biz bilan aloqa» suhbatiga o'tadi."""
    Room, Message = apps.get_model("community", "ChatRoom"), apps.get_model("community", "ChatMessage")
    ReadState, Support = apps.get_model("community", "ChatReadState"), apps.get_model("community", "SupportChat")
    admins = set(apps.get_model("accounts", "User").objects.filter(role="admin").values_list("id", flat=True))
    groups = defaultdict(list)
    for room in Room.objects.filter(kind="direct").order_by("id"):
        if (room.user_a_id in admins) != (room.user_b_id in admins):
            groups[room.user_b_id if room.user_a_id in admins else room.user_a_id].append(room.pk)
    for user_id, rooms in groups.items():
        rows = list(Message.objects.filter(room__in=rooms).order_by("id").values_list("id", "room_id", "sender_id", "created_at"))
        if rows:
            read = {(s.room_id, s.user_id == user_id): s.last_message_id for s in ReadState.objects.filter(room__in=rooms)}
            ids, mine = [r[0] for r in rows], [r[0] for r in rows if r[2] == user_id]
            target = Room.objects.create(kind="support", student_id=user_id)
            Support.objects.create(
                room=target, waiting=rows[-1][2] == user_id, last_message_at=rows[-1][3], last_user_message_id=max(mine, default=0),
                staff_read_id=_read_upto(ids, [pk for pk, room, sender, _ in rows if sender == user_id and pk > read.get((room, False), 0)]))
            ReadState.objects.create(room=target, user_id=user_id, last_message_id=_read_upto(
                ids, [pk for pk, room, sender, _ in rows if sender != user_id and pk > read.get((room, True), 0)]))
            Message.objects.filter(room__in=rooms).update(room=target)
        Room.objects.filter(pk__in=rooms).delete()


def notify_unread(apps, schema_editor):
    """Xabarlar menyusi yo'qoladi: talaba hali o'qimagan javoblar qo'ng'iroqchada ko'rinsin (har suhbatdan bittadan)."""
    Message, Notification = apps.get_model("community", "ChatMessage"), apps.get_model("community", "Notification")
    ReadState = apps.get_model("community", "ChatReadState")
    read = Coalesce(Subquery(ReadState.objects.filter(room=OuterRef("room_id"), user=OuterRef("room__student_id")).values("last_message_id")[:1]), Value(0))
    rows = (Message.objects.filter(room__kind__in=["course", "item"]).exclude(sender=F("room__student")).annotate(read=read).filter(id__gt=F("read"))
            .order_by("id").values_list("room_id", "room__student_id", "sender__first_name", "sender__last_name", "sender__username", "body"))
    last = {row[0]: row for row in rows}
    for room_id, student_id, first, surname, login, body in last.values():
        Notification.objects.create(user_id=student_id, url=f"/xabarlar/{room_id}/ochish/", text=f"💬 {f'{first} {surname}'.strip() or login}: {body}"[:255])


class Migration(migrations.Migration):
    dependencies = [("community", "0006_support_chat"), ("accounts", "0005_support_chat")]

    operations = [migrations.RunPython(move, migrations.RunPython.noop), migrations.RunPython(notify_unread, migrations.RunPython.noop)]
