"""Qaysi mavzu, test va topshiriqlar ko'rinadi: savatdagilar hech kimga, qoralamalar talabalarga chiqmaydi.

  Quiz.objects            savatdagilarsiz (kurs.quizzes.all(), prefetch va formalar ham shunday)
  Quiz.objects.live()     shundan talabaga ochiqlari: mavzusi qoralama yoki ochilish vaqti kelmaganlarsiz
  Quiz.everything         hammasi, savatdagilar ham (courses/trash.py)

Natijalar (Attempt, Submission...) ham shunday: savatdagi testning natijasi hisobga kirmaydi, test qaytarilsa o'zi qaytadi.
Diqqat: boshqa jadvaldan bog'lanish (question__quiz__title) menejerdan o'tmaydi, u yerda quiz__trash__isnull=True yoziladi.
"""
from django.db import models
from django.db.models import Q
from django.utils import timezone


class TopicQuerySet(models.QuerySet):
    def live(self):
        return self.filter(publish_at__lte=timezone.now())

    def waiting(self):
        """Hali ochilmaganlar: qoralama yoki vaqti belgilangan."""
        return self.exclude(publish_at__isnull=False, publish_at__lte=timezone.now())


class ItemQuerySet(models.QuerySet):
    """Test, topshiriq va ochiq savollar. Mavzuga bog'lanmagani (modul testi, yakuniy ish) doim ochiq."""

    def live(self):
        return self.filter(Q(topic__isnull=True) | Q(topic__publish_at__lte=timezone.now()))


def kept(*paths, queryset=models.QuerySet):
    """Savatdagilarni chiqarmaydigan menejer. paths — savat belgisigacha yo'l: "trash", "quiz__trash"."""
    class KeptManager(models.Manager.from_queryset(queryset)):
        def get_queryset(self):
            return super().get_queryset().filter(**{f"{path}__isnull": True for path in paths})

    return KeptManager()
