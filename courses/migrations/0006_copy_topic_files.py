from django.db import migrations


def copy_files(apps, schema_editor):
    """Mavzuning yagona fayli yangi ro'yxatning birinchi fayli bo'ladi (fayl diskda joyida qoladi)."""
    Topic, TopicFile = apps.get_model("courses", "Topic"), apps.get_model("courses", "TopicFile")
    for topic in Topic.objects.exclude(attachment="").iterator():
        try:
            size = topic.attachment.size
        except OSError:              # fayl diskdan o'chirilgan: yozuv baribir saqlanadi
            size = 0
        TopicFile.objects.create(topic=topic, file=topic.attachment.name, name=topic.attachment.name.rsplit("/", 1)[-1], size=size)


def restore_first(apps, schema_editor):
    Topic, TopicFile = apps.get_model("courses", "Topic"), apps.get_model("courses", "TopicFile")
    for f in TopicFile.objects.order_by("-id").iterator():
        Topic.objects.filter(pk=f.topic_id).update(attachment=f.file.name)


class Migration(migrations.Migration):

    dependencies = [("courses", "0005_topic_files")]

    operations = [migrations.RunPython(copy_files, restore_first)]
