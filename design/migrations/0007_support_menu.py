from django.db import migrations, models


def replace_messages(apps, schema_editor):
    """«Xabarlar» bandi o'rnida «Biz bilan aloqa»: tartibi, kimga ko'rinishi va o'qilmaganlar soni saqlanadi."""
    NavItem = apps.get_model("design", "NavItem")
    items = NavItem.objects.filter(route="community:inbox")
    if not items.exists():
        last = NavItem.objects.filter(parent=None).order_by("-order").first()
        NavItem.objects.create(label="Biz bilan aloqa", icon="🎧", route="community:support", order=last.order + 1 if last else 1, badge="messages",
                               show_anonymous=False, show_student=True, show_teacher=True, show_admin=True)
    items.update(label="Biz bilan aloqa", icon="🎧", route="community:support")


def restore_messages(apps, schema_editor):
    apps.get_model("design", "NavItem").objects.filter(route="community:support").update(label="Xabarlar", icon="✉️", route="community:inbox")


class Migration(migrations.Migration):

    dependencies = [
        ("design", "0006_grading_menu"),
    ]

    operations = [
        migrations.AlterField(
            model_name="navitem",
            name="route",
            field=models.CharField(
                blank=True,
                choices=[
                    ("home", "Bosh sahifa / Panel"),
                    ("courses:course_list", "Kurslar"),
                    ("analytics:overview", "Statistika"),
                    ("community:thread_list", "Forum"),
                    ("community:support", "Biz bilan aloqa (chat)"),
                    ("community:notifications", "Bildirishnomalar"),
                    ("courses:my_students", "Talabalarim"),
                    ("assessments:desk", "Baholash"),
                    ("assessments:plagiarism_list", "Plagiat nazorati"),
                    ("accounts:admin_panel", "Boshqaruv paneli"),
                    ("courses:course_create", "Yangi kurs yaratish"),
                    ("accounts:profile", "Profil sozlamalari"),
                    ("accounts:login", "Kirish"),
                    ("accounts:register", "Ro'yxatdan o'tish"),
                ],
                help_text="Ro'yxatdan tanlang YOKI quyida tashqi/ixtiyoriy havola kiriting",
                max_length=60,
                verbose_name="Ichki sahifa",
            ),
        ),
        migrations.RunPython(replace_messages, restore_messages),
    ]
