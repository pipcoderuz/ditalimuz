from django.db import migrations


def add_field(apps, schema_editor):
    """Kurs formasiga «Faqat taklif bilan» (design/course_form.py, BUILTINS): «Talabalarga ko'rinsin»dan keyin turadi."""
    form = apps.get_model("design", "FormDefinition").objects.filter(purpose="course").order_by("pk").first()
    if form is None:                       # yangi saytda maydonlarni get_definition() yaratadi
        return
    fields = apps.get_model("design", "FormFieldDef").objects.filter(form=form)
    own = fields.filter(key="invite_only").first()
    if own:                                # admin shu nomli o'z maydonini ochgan bo'lsa, unga tegilmaydi
        return
    rows = list(fields.order_by("order", "pk"))
    place = next((n for n, f in enumerate(rows, start=1) if f.key == "is_published" and f.builtin), len(rows))
    new = fields.model(
        form=form, builtin=True, key="invite_only", label="Faqat taklif bilan", field_type="checkbox",
        help_text="Kurs katalogda ko'rinmaydi. Talaba taklif havolasi yoki siz yuklagan ro'yxat orqali qo'shiladi.")
    rows.insert(place, new)
    for n, f in enumerate(rows, start=1):
        f.order = n
        f.save()


def remove_field(apps, schema_editor):
    """Eski kod bu maydonni bilmaydi: qolib ketsa, kurs formasi ochilmaydi."""
    apps.get_model("design", "FormFieldDef").objects.filter(form__purpose="course", key="invite_only", builtin=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("design", "0009_notifications_menu"),
        ("courses", "0010_invites_and_announcements"),
    ]

    operations = [migrations.RunPython(add_field, remove_field)]
