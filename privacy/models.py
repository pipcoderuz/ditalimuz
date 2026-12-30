from django.conf import settings
from django.db import models


class Policy(models.Model):
    """Maxfiylik matnining bir nashri. Nashr qilingan yozuv o'zgarmaydi: foydalanuvchi aynan qaysi matnga rozi bo'lgani bilinib tursin.

    published_at bo'sh — qoralama (ko'pi bilan bitta). Kuchdagi matn — eng oxirgi nashr qilingani."""

    text_uz = models.TextField("O'zbekcha matn")
    text_ru = models.TextField("Ruscha matn")
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-published_at", "-id"]

    @classmethod
    def current(cls):
        return cls.objects.filter(published_at__isnull=False).first()

    @classmethod
    def draft(cls):
        return cls.objects.filter(published_at=None).first()


class Consent(models.Model):
    """Ro'yxatdan o'tishda berilgan rozilik: kim, qaysi matnga va qachon."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="consents")
    policy = models.ForeignKey(Policy, on_delete=models.PROTECT, related_name="consents")
    given_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-given_at", "-id"]


class DeletionRequest(models.Model):
    """Foydalanuvchining «Hisobimni o'chirish» so'rovi. O'chirishni administrator tasdiqlaydi.

    Hisob o'chgach yozuv faqat sana va natija uchun qoladi: user bo'shaydi, sabab ham tozalanadi."""

    class Status(models.TextChoices):
        PENDING = "pending", "Kutilmoqda"
        CANCELLED = "cancelled", "Bekor qilingan"
        REJECTED = "rejected", "Rad etilgan"
        DONE = "done", "O'chirilgan"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="deletion_requests")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reason = models.TextField(max_length=1000, blank=True)
    answer = models.CharField(max_length=500, blank=True)               # rad etilsa — nega
    created_at = models.DateTimeField(auto_now_add=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["user"], condition=models.Q(status="pending"), name="one_open_deletion_request")]
