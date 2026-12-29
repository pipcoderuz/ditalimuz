import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

SEEN_FOR = timedelta(minutes=3)          # xizmat shu vaqtdan beri belgi bermasa — ishlamayapti
CODE_LIFE = timedelta(hours=1)


class TelegramBot(models.Model):
    """Botning holati (yagona yozuv). Uni faqat xizmat yangilaydi: manage.py run_telegram."""

    username = models.CharField(max_length=64, blank=True)
    offset = models.BigIntegerField(default=0)                       # Telegram'dan keyingi olinadigan yangilik
    seen_at = models.DateTimeField(null=True, blank=True)            # Telegram bilan oxirgi muvaffaqiyatli aloqa
    error = models.CharField(max_length=300, blank=True)

    @classmethod
    def get(cls):
        return cls.objects.get_or_create(pk=1)[0]

    @property
    def is_running(self):
        return bool(self.username) and self.seen_at is not None and timezone.now() - self.seen_at < SEEN_FOR


class TelegramLink(models.Model):
    """Foydalanuvchi ulagan Telegram. Bitta Telegram'ga bir nechta sayt hisobi ulanishi mumkin."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="telegram")
    chat_id = models.BigIntegerField(db_index=True)
    name = models.CharField(max_length=150, blank=True)              # sahifada ko'rsatish uchun: @username yoki ismi
    muted = models.JSONField(default=list, blank=True)               # o'chirilgan xabar turlari (service.KINDS)
    linked_at = models.DateTimeField(default=timezone.now)


def new_code():
    return secrets.token_urlsafe(24)


class TelegramCode(models.Model):
    """Ulash havolasidagi bir martalik kod: t.me/<bot>?start=<kod>."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    code = models.CharField(max_length=64, unique=True, default=new_code)
    created_at = models.DateTimeField(default=timezone.now)

    @classmethod
    def for_user(cls, user):
        """Muddati yarmidan ko'p qolgan kod qayta ishlatiladi: ikki oynada ochilgan sahifaning ikkalasi ham ishlasin."""
        row, _ = cls.objects.get_or_create(user=user)
        if timezone.now() - row.created_at > CODE_LIFE / 2:
            row.code, row.created_at = new_code(), timezone.now()
            row.save(update_fields=["code", "created_at"])
        return row.code


class TelegramMessage(models.Model):
    """Yuboriladigan xabarlar navbati. Sayt faqat shu yerga yozadi, Telegram'ga xizmat yuboradi."""

    link = models.ForeignKey(TelegramLink, on_delete=models.CASCADE, related_name="messages")
    kind = models.CharField(max_length=10)
    # Matn bo'sh bo'lsa, bildirishnomaniki olinadi. Sahifada o'qib bo'lingan narsa yuborilmaydi
    notification = models.ForeignKey("community.Notification", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    chat_message = models.ForeignKey("community.ChatMessage", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    text = models.TextField(blank=True)
    path = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    send_after = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["send_after"], condition=models.Q(sent_at=None), name="telegram_waiting")]


class DeadlineReminder(models.Model):
    """Yuborilgan eslatma. Muddat o'zgarsa, yangi muddat uchun yana bitta eslatma boradi."""

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    assignment = models.ForeignKey("assessments.Assignment", on_delete=models.CASCADE, related_name="+")
    due_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["student", "assignment", "due_at"], name="one_reminder_per_deadline")]


class WeeklySummary(models.Model):
    """O'qituvchiga shu haftaning xulosasi tayyorlangan (orqada qolgan talaba bo'lmasa ham yoziladi)."""

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    week = models.DateField()                                        # dushanba

    class Meta:
        constraints = [models.UniqueConstraint(fields=["teacher", "week"], name="one_summary_per_week")]
