from django.db import migrations


def read_bells(apps, schema_editor):
    """Shaxsiy yozishmalar va forum yopildi: ularning o'qilmagan bildirishnomasi menyudagi sonda osilib turmasin. Xabarlarning o'zi bazada qoladi."""
    unread = apps.get_model("community", "Notification").objects.filter(is_read=False)
    rooms = apps.get_model("community", "ChatRoom").objects.filter(kind="direct").values_list("pk", flat=True)
    unread.filter(url__in=[f"/xabarlar/{pk}/ochish/" for pk in rooms]).update(is_read=True)
    unread.filter(url__startswith="/forum/").update(is_read=True)


class Migration(migrations.Migration):
    dependencies = [("community", "0007_move_admin_chats")]

    operations = [migrations.RunPython(read_bells, migrations.RunPython.noop)]
