from django.db import migrations, models

# design/course_form.py dagi CATALOG_FIELDS bilan bir xil (yangi o'rnatilgan saytda maydonlarni o'sha yerdagi get_definition yaratadi)
FIELDS = [
    ("yonalish", "Yo'nalish", "Dasturlash asoslari\nVeb dasturlash\nMobil ilovalar\nMa'lumotlar tahlili\nSun'iy intellekt\nBoshqa"),
    ("daraja", "Daraja", "Boshlang'ich\nO'rta\nYuqori"),
]


def open_catalog(apps, schema_editor):
    """Menyudagi «Kurslar» mehmonga ham ko'rinadi; kurs formasiga «Yo'nalish» va «Daraja» qo'shiladi. Admin tuzgan maydon bo'lsa, u o'zgartirilmaydi."""
    apps.get_model("design", "NavItem").objects.filter(route="courses:course_list").update(show_anonymous=True)
    form = apps.get_model("design", "FormDefinition").objects.filter(purpose="course").order_by("pk").first()
    if form is None:
        return
    fields = apps.get_model("design", "FormFieldDef").objects.filter(form=form)
    order = max(fields.values_list("order", flat=True), default=0)
    for key, label, choices in FIELDS:
        own = fields.filter(models.Q(key=key) | models.Q(label__iexact=label))
        if own.exists():
            own.filter(field_type__in=("select", "multiselect"), is_active=True).update(in_catalog=True)
            continue
        order += 1
        fields.create(form=form, key=key, label=label, field_type="select", choices_text=choices, in_catalog=True, half_width=True, order=order)


class Migration(migrations.Migration):

    dependencies = [
        ("design", "0007_support_menu"),
    ]

    operations = [
        migrations.AddField(
            model_name="formfielddef",
            name="in_catalog",
            field=models.BooleanField(default=False, verbose_name="Kurslar katalogida filtr bo'lsin"),
        ),
        migrations.RunPython(open_catalog, migrations.RunPython.noop),
    ]
