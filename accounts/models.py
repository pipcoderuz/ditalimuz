from datetime import timedelta

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from design.texts import display

ONLINE = timedelta(seconds=100)      # ochiq sahifa har 45 soniyada belgi beradi (assets/src/app.js)

class PlatformSettings(models.Model):
    """Platformaning umumiy sozlamalari (yagona yozuv). Admin boshqaradi."""

    progressive_learning = models.BooleanField(
        "Progressiv o'qitish (qat'iy ketma-ketlik)",
        default=True,
        help_text="Yoqilsa: mavzu → mavzu, modul → modul ketma-ketligi majburiy bo'ladi.",
    )
    plagiarism_threshold = models.PositiveSmallIntegerField(
        "Plagiat ogohlantirish chegarasi (%)", default=70, help_text="Shu foizdan yuqori o'xshashlik 'flag' qilinadi."
    )

    chat_enabled = models.BooleanField("Chat yoqilgan", default=True, help_text="O'chirilsa, hech kim xabar yoza olmaydi.")
    forum_enabled = models.BooleanField(
        "Forum yoqilgan", default=False,
        help_text="Forumda talabalar bir-biriga ham yoza oladi. O'chirilsa, forum menyuda va kurs sahifasida ko'rinmaydi, yozilgan savollar saqlanib turadi.",
    )
    # «Biz bilan aloqa» chati: /aloqa/ sahifasining o'zida sozlanadi (community/support.py)
    support_enabled = models.BooleanField("«Biz bilan aloqa» chati yoqilgan", default=True)
    support_off_at = models.DateTimeField("Chat o'zi o'chadigan vaqt", null=True, blank=True)
    support_idle_hours = models.PositiveSmallIntegerField("Jim turgan suhbat necha soatda yopiladi", default=0)      # 0: yopilmaydi

    class Meta:
        verbose_name = "Platforma sozlamalari"
        verbose_name_plural = "Platforma sozlamalari"

    def __str__(self):
        return "Platforma sozlamalari"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1
        kwargs.pop("force_insert", None)  # create() ham mavjud yozuvni yangilasin, unique xatosi chiqmasin
        super().save(**kwargs)

    def delete(self, *args, **kwargs):  # yagona yozuvni o'chirib bo'lmaydi
        return


class User(AbstractUser):
    class Role(models.TextChoices):
        STUDENT = "student", "Talaba"
        TEACHER = "teacher", "O'qituvchi"
        ADMIN = "admin", "Administrator"

    class Approval(models.TextChoices):
        APPROVED = "approved", "Tasdiqlangan"
        PENDING = "pending", "Tasdiq kutilmoqda"
        REJECTED = "rejected", "Rad etilgan"

    class Gender(models.TextChoices):
        FEMALE = "female", "Ayol"
        MALE = "male", "Erkak"

    role = models.CharField("Rol", max_length=10, choices=Role.choices, default=Role.STUDENT)
    approval_status = models.CharField("Tasdiq holati", max_length=10, choices=Approval.choices, default=Approval.APPROVED)
    avatar = models.ImageField("Rasm (avatar)", upload_to="avatars/", blank=True)
    bio = models.TextField("O'zi haqida", blank=True)
    gender = models.CharField("Jinsi", max_length=6, choices=Gender.choices, blank=True, default="")   # bo'sh: ko'rsatilmagan
    phone = models.CharField("Telefon", max_length=30, blank=True)
    github_username = models.CharField("GitHub username", max_length=60, blank=True)
    language = models.CharField("Sayt tili", max_length=2, blank=True, default="", editable=False)   # bo'sh: hali tanlamagan
    last_seen = models.DateTimeField("Saytda oxirgi marta", null=True, blank=True, editable=False)
    extra_data = models.JSONField("Qo'shimcha ma'lumotlar", default=dict, blank=True,
                                  help_text="Admin qo'shgan forma maydonlari qiymatlari")

    class Meta:
        verbose_name = "Foydalanuvchi"
        verbose_name_plural = "Foydalanuvchilar"

    def save(self, *args, **kwargs):
        if self.is_superuser:  # createsuperuser orqali yaratilganlar Administrator bo'ladi
            self.role = self.Role.ADMIN
        if self.role == self.Role.ADMIN:
            self.is_staff = True
            self.is_superuser = True
            self.approval_status = self.Approval.APPROVED
        super().save(*args, **kwargs)

    get_role_display = display("role")
    get_gender_display = display("gender")

    @property
    def is_student(self):
        return self.role == self.Role.STUDENT

    @property
    def is_teacher(self):
        return self.role == self.Role.TEACHER

    @property
    def is_platform_admin(self):
        return self.role == self.Role.ADMIN

    @property
    def can_teach(self):
        return self.role in (self.Role.TEACHER, self.Role.ADMIN)

    @property
    def is_online(self):
        return self.last_seen is not None and timezone.now() - self.last_seen < ONLINE

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    @property
    def initials(self):
        parts = (self.get_full_name() or self.username).split()
        return "".join(p[0] for p in parts[:2]).upper()
