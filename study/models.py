from django.conf import settings
from django.db import models


class LessonNote(models.Model):
    """Talabaning dars yonidagi shaxsiy eslatmasi: har mavzuga bitta. O'qituvchi va administrator sahifalarida ko'rsatilmaydi."""

    MAX_LENGTH = 5000

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="lesson_notes")
    topic = models.ForeignKey("courses.Topic", on_delete=models.CASCADE, related_name="notes")
    text = models.TextField(max_length=MAX_LENGTH)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["student", "topic"], name="one_note_per_topic")]
