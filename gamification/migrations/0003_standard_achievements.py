from django.db import migrations

# Avval barcha kurslarda bir xil bo'lgan yutuqlar endi har kursning o'z yozuviga aylanadi: (kod, belgisi, shart, qiymat)
STANDARD = [
    ("first_step", "👣", "topics_done", 1),
    ("perfect_score", "🏆", "quiz_score", 100),
    ("fast_coder", "⚡", "early", 1),
    ("bug_hunter", "🐞", "bug_hunt", 0),
    ("graduate", "🎓", "course_done", 0),
]


def forwards(apps, schema_editor):
    Course = apps.get_model("courses", "Course")
    Achievement = apps.get_model("gamification", "Achievement")
    UserBadge = apps.get_model("gamification", "UserBadge")
    for course_id in Course.objects.values_list("pk", flat=True):
        for code, icon, rule, value in STANDARD:
            item, _ = Achievement.objects.get_or_create(course_id=course_id, code=code, defaults={"icon": icon, "rule": rule, "value": value})
            UserBadge.objects.filter(course_id=course_id, code=code, achievement=None).update(achievement=item)


class Migration(migrations.Migration):
    dependencies = [("gamification", "0002_achievements")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
