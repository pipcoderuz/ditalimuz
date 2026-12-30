from django import template

from study.models import LessonNote

register = template.Library()


@register.inclusion_tag("study/_note.html", takes_context=True)
def lesson_note(context, topic):
    """{% lesson_note topic %} — dars yonidagi shaxsiy eslatma oynasi (faqat kursga yozilgan talabaga chiqariladi)."""
    note = LessonNote.objects.filter(student=context["user"], topic=topic).first()
    return {"topic": topic, "text": note.text if note else "", "max_length": LessonNote.MAX_LENGTH, "preview": context["request"].preview,
            "csrf_token": context.get("csrf_token")}
