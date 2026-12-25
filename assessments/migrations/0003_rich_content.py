"""Savol, variant, izoh va javoblar rich text bo'ldi.

Eski yozuvlar oddiy matn. Ularning ko'pi o'zgarishsiz to'g'ri ko'rinadi, faqat ichida HTML teg yozilganlari
(masalan «<p> tegi nima qiladi?») endi haqiqiy teg deb o'qilardi — shularni belgilar saqlangan HTML'ga o'tkazamiz.
"""
import re

from django.db import migrations, models
from django.utils.html import escape

LOOKS_LIKE_HTML = re.compile(r"<\s*(p|div|h[1-6]|ul|ol|li|pre|table|blockquote|br|img|iframe|strong|em|a|span)\b", re.I)
FIELDS = [
    ("assessments", "Question", ("text", "explanation")),
    ("assessments", "Choice", ("text",)),
    ("assessments", "OpenAnswer", ("text", "feedback")),
    ("assessments", "Submission", ("comment", "teacher_comment")),
    ("courses", "Module", ("description",)),
]


def to_html(value):
    parts = re.split(r"\n{2,}", value.replace("\r\n", "\n").strip())
    return "".join(f"<p>{escape(p).replace(chr(10), '<br>')}</p>" for p in parts if p.strip())


def escape_plain_text(apps, schema_editor):
    for app, model_name, fields in FIELDS:
        model = apps.get_model(app, model_name)
        for name in fields:
            for pk, value in model.objects.filter(**{f"{name}__contains": "<"}).values_list("pk", name):
                if LOOKS_LIKE_HTML.search(value):
                    model.objects.filter(pk=pk).update(**{name: to_html(value)})   # update(): auto_now sanalari o'zgarmaydi


class Migration(migrations.Migration):

    dependencies = [
        ("assessments", "0002_assignment_topic_question_code_language_quiz_topic_and_more"),
        ("courses", "0003_backfill_started_at"),
    ]

    operations = [
        migrations.AlterField(model_name="choice", name="text", field=models.TextField(verbose_name="Variant")),
        migrations.RunPython(escape_plain_text, migrations.RunPython.noop),
    ]
