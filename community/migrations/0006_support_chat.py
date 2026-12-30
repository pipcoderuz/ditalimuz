import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("assessments", "0007_merge_code_checks_plagiarism"),
        ("community", "0005_merge_topic_rooms"),
        ("courses", "0008_groups_and_access"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SupportChat",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("waiting", models.BooleanField(default=False)),
                ("last_message_at", models.DateTimeField(blank=True, null=True)),
                ("last_user_message_id", models.PositiveBigIntegerField(default=0)),
                ("staff_read_id", models.PositiveBigIntegerField(default=0)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("blocked_at", models.DateTimeField(blank=True, null=True)),
                ("blocked_until", models.DateTimeField(blank=True, null=True)),
                ("block_reason", models.CharField(blank=True, max_length=300)),
            ],
        ),
        migrations.AlterField(
            model_name="chatroom",
            name="kind",
            field=models.CharField(
                choices=[
                    ("direct", "Shaxsiy"),
                    ("course", "Kurs bo'yicha"),
                    ("item", "Topshiriq bo'yicha"),
                    ("support", "Biz bilan aloqa"),
                ],
                default="direct",
                max_length=10,
            ),
        ),
        migrations.AddConstraint(
            model_name="chatroom",
            constraint=models.UniqueConstraint(
                condition=models.Q(("kind", "support")),
                fields=("student",),
                name="unique_support_room",
            ),
        ),
        migrations.AddField(
            model_name="supportchat",
            name="blocked_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="supportchat",
            name="room",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="support",
                to="community.chatroom",
            ),
        ),
    ]
