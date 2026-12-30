from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0004_user_gender"),
    ]

    operations = [
        migrations.AddField(
            model_name="platformsettings",
            name="support_enabled",
            field=models.BooleanField(
                default=True, verbose_name="«Biz bilan aloqa» chati yoqilgan"
            ),
        ),
        migrations.AddField(
            model_name="platformsettings",
            name="support_idle_hours",
            field=models.PositiveSmallIntegerField(
                default=0, verbose_name="Jim turgan suhbat necha soatda yopiladi"
            ),
        ),
        migrations.AddField(
            model_name="platformsettings",
            name="support_off_at",
            field=models.DateTimeField(
                blank=True, null=True, verbose_name="Chat o'zi o'chadigan vaqt"
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="last_seen",
            field=models.DateTimeField(
                blank=True,
                editable=False,
                null=True,
                verbose_name="Saytda oxirgi marta",
            ),
        ),
    ]
