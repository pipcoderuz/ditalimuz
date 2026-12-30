from django.conf import settings
from django.db import models


class LoginGuard(models.Model):
    """Ketma-ket noto'g'ri parol hisobi (ops/guard.py): login+manzil yoki faqat manzil bo'yicha."""

    key = models.CharField(max_length=64, unique=True)          # ochiq login va IP saqlanmaydi, faqat xeshi
    failures = models.PositiveIntegerField(default=0)
    last_failure = models.DateTimeField()
    blocked_until = models.DateTimeField(null=True, blank=True)


class ConfirmedEmail(models.Model):
    """Egasi tasdiqlagan email. Foydalanuvchi emailini almashtirsa, bu yozuv mos kelmay qoladi va qayta tasdiqlanadi."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="confirmed_email")
    email = models.EmailField()
    confirmed_at = models.DateTimeField(auto_now=True)


class SiteError(models.Model):
    """Serverda chiqqan xato. Bir xil xato bitta yozuv bo'ladi, faqat soni oshadi (ops/errors.py)."""

    signature = models.CharField(max_length=64, unique=True)
    title = models.CharField(max_length=300)
    place = models.CharField(max_length=300, blank=True)        # GET /kurslar/… yoki jurnal nomi
    details = models.TextField(blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    count = models.PositiveIntegerField(default=1)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField(db_index=True)
    is_open = models.BooleanField(default=True)

    class Meta:
        ordering = ["-last_seen"]

    def __str__(self):
        return self.title


class BackupRun(models.Model):
    """Zaxira nusxa natijasi. Fayllarning o'zi BACKUP_DIR papkasida."""

    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(auto_now_add=True)
    ok = models.BooleanField()
    size = models.PositiveBigIntegerField(default=0)            # shu nusxa diskda qo'shimcha egallagan joy
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-finished_at"]
