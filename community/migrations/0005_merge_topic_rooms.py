from collections import defaultdict

from django.db import migrations


def merge(apps, schema_editor):
    """Har mavzudagi alohida chatlar kursning bitta chatiga yig'iladi. Xabar qaysi mavzuda yozilgani message.topic da qoladi."""
    Room, Message = apps.get_model("community", "ChatRoom"), apps.get_model("community", "ChatMessage")
    ReadState, Topic = apps.get_model("community", "ChatReadState"), apps.get_model("courses", "Topic")
    course_of = dict(Topic.objects.values_list("id", "module__course_id"))

    for room in Room.objects.filter(kind="item").iterator():
        Room.objects.filter(pk=room.pk).update(course_id=course_of[room.topic_id])

    groups = defaultdict(list)
    for room in Room.objects.filter(kind="topic").order_by("id"):
        groups[course_of[room.topic_id], room.student_id].append(room)
    for (course_id, student_id), rooms in groups.items():
        ids = [r.pk for r in rooms]
        if not Message.objects.filter(room__in=ids).exists():
            continue                # bo'sh xona: kerak bo'lganda kurs chati o'zi yaratiladi
        target = Room.objects.create(kind="course", course_id=course_id, student_id=student_id)
        last = Message.objects.filter(room__in=ids).order_by("-id").values_list("id", flat=True).first()
        read = {(s.user_id, s.room_id): s.last_message_id for s in ReadState.objects.filter(room__in=ids)}
        for user_id in {user for user, _ in read}:
            # eng eski o'qilmagan xabargacha o'qilgan hisoblanadi: birorta yangi xabar ko'zdan qochmaydi
            upto = last
            for room_id in ids:
                unread = (Message.objects.filter(room=room_id, id__gt=read.get((user_id, room_id), 0)).exclude(sender=user_id)
                          .order_by("id").values_list("id", flat=True).first())
                if unread:
                    upto = min(upto, unread - 1)
            ReadState.objects.create(room=target, user_id=user_id, last_message_id=upto)
        for room in rooms:
            Message.objects.filter(room=room).update(room=target, topic_id=room.topic_id)
    Room.objects.filter(kind="topic").delete()


def split(apps, schema_editor):
    """Orqaga: har xabar o'z mavzusi chatiga qaytadi, mavzusi yo'qlari kursning birinchi mavzusiga. Hammasi o'qilgan hisoblanadi."""
    Room, Message = apps.get_model("community", "ChatRoom"), apps.get_model("community", "ChatMessage")
    ReadState, Topic = apps.get_model("community", "ChatReadState"), apps.get_model("courses", "Topic")
    for room in Room.objects.filter(kind="course"):
        first = Topic.objects.filter(module__course=room.course_id).order_by("module__order", "order", "id").first()
        for topic_id in set(Message.objects.filter(room=room).order_by().values_list("topic_id", flat=True)):
            if not (topic_id or first):
                continue
            target, _ = Room.objects.get_or_create(kind="topic", topic_id=topic_id or first.pk, student_id=room.student_id)
            Message.objects.filter(room=room, topic_id=topic_id).update(room=target)
            last = Message.objects.filter(room=target).order_by("-id").values_list("id", flat=True).first()
            for state in ReadState.objects.filter(room=room):
                ReadState.objects.update_or_create(room=target, user_id=state.user_id, defaults={"last_message_id": last})
    Room.objects.filter(kind="course").delete()


class Migration(migrations.Migration):
    dependencies = [("community", "0004_course_rooms"), ("courses", "0007_remove_topic_attachment")]

    operations = [migrations.RunPython(merge, split)]
