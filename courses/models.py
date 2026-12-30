import secrets
import uuid
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils import timezone

from design.bilingual import BilingualCharField, BilingualModel, BilingualTextField
from design.texts import RU, UZ, display, language, tr

from .live import TopicQuerySet, kept


class CourseQuerySet(models.QuerySet):
    def public(self):
        """Hammaga, mehmonga ham ko'rinadigan kurslar: katalog, tavsiya, qidiruv tizimlari. Course.is_public ning ro'yxat uchun ko'rinishi."""
        return self.filter(is_published=True, invite_only=False)

    def visible_to(self, user):
        """Course.can_view() ning ro'yxat uchun ko'rinishi."""
        seen = models.Q(is_published=True, invite_only=False)
        if user.is_authenticated:
            seen |= models.Q(pk__in=Course.objects.managed_by(user).values("pk"))
            for people in ("enrollments__student", "chat_responders", "groups__teachers"):
                seen |= models.Q(is_published=True, pk__in=Course.objects.filter(**{people: user}).values("pk"))
        return self.filter(seen)

    def managed_by(self, user):
        """Course.can_manage() ning ro'yxat uchun ko'rinishi."""
        if user.is_platform_admin:
            return self.all()
        if not user.is_teacher:
            return self.none()
        return self.filter(models.Q(teacher=user) | models.Q(pk__in=Course.co_teachers.through.objects.filter(user=user).values("course")))

    def generally_taught_by(self, user):
        """Course.general_teachers() ning ro'yxat uchun ko'rinishi."""
        shared = models.Q(pk__in=Course.co_teachers.through.objects.filter(user=user).values("course"))
        return self.filter(models.Q(teacher=user) | shared & (models.Q(groups_divided=False) | models.Q(teacher=None)))


class Course(BilingualModel):
    title = BilingualCharField("Nomi", max_length=200)
    title_ru = models.CharField("Nomi (ruscha)", max_length=200, blank=True)
    slug = models.SlugField("Slug", unique=True)
    description = BilingualTextField("Tavsif")
    description_ru = models.TextField("Tavsif (ruscha)", blank=True)
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="courses_taught", verbose_name="O'qituvchi"
    )
    # Ikkalasi «Guruhlar va o'qituvchilar» sahifasida o'zgaradi (courses/people.py)
    co_teachers = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, editable=False, related_name="courses_shared")
    groups_divided = models.BooleanField(default=False, editable=False)
    start_date = models.DateField("Boshlanish sanasi (ixtiyoriy)", null=True, blank=True)
    end_date = models.DateField("Tugash sanasi (ixtiyoriy)", null=True, blank=True)
    is_published = models.BooleanField("Talabalarga ko'rinsin", default=True)
    invite_only = models.BooleanField(
        "Faqat taklif bilan", default=False,
        help_text="Kurs katalogda ko'rinmaydi. Talaba taklif havolasi yoki siz yuklagan ro'yxat orqali qo'shiladi.")
    chat_responders = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="chat_courses", verbose_name="Chat javobgarlari",
        limit_choices_to={"role__in": ["teacher", "admin"]},
        help_text="Talabalarning shu kurs bo'yicha xabarlari kimga borishini admin belgilaydi. Bo'sh qolsa — kurs o'qituvchisiga.",
    )
    # Sinov darsi: saytga kirmagan mehmon ham ochadigan bitta mavzu (courses/access.py, trial_open). «Modul va mavzular» sahifasida tanlanadi
    trial_topic = models.ForeignKey("courses.Topic", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    # Admin qo'shgan maydonlar qiymati: {kalit: qiymat}. Maydon olib tashlansa ham bu yerdan o'chirilmaydi.
    extra_data = models.JSONField("Qo'shimcha ma'lumotlar", default=dict, blank=True, editable=False)
    extra_data_ru = models.JSONField("Qo'shimcha ma'lumotlar (ruscha)", default=dict, blank=True, editable=False)     # faqat matnli maydonlar
    created_at = models.DateTimeField(auto_now_add=True)

    objects = CourseQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Kurs"
        verbose_name_plural = "Kurslar"

    def __str__(self):
        return self.title

    def clean(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError(tr("Tugash sanasi boshlanish sanasidan oldin bo'lishi mumkin emas."))

    def get_absolute_url(self):
        return reverse("courses:course_detail", args=[self.slug])

    def can_manage(self, user):
        """Kurs kontentini tahrirlash va baholash: kursning istalgan o'qituvchisi. Qaysi talabani ko'rishi — courses/access.py."""
        if self.can_own(user):
            return True
        return user.is_authenticated and user.is_teacher and self.co_teachers.filter(pk=user.pk).exists()

    @property
    def is_public(self):
        """Kursni hamma, mehmon ham ko'radi va istagan talaba yoziladi."""
        return self.is_published and not self.invite_only

    def can_view(self, user):
        """Kurs sahifasi ochiladimi. Yopiq kursni faqat a'zolari va o'qituvchilari ko'radi. Darslarni ochish — courses/access.py."""
        return self.is_public or Course.objects.visible_to(user).filter(pk=self.pk).exists()

    def can_own(self, user):
        """O'qituvchilar va guruhlarni belgilash, kursni o'chirish: asosiy o'qituvchi yoki administrator."""
        return user.is_authenticated and (user.is_platform_admin or (user.is_teacher and self.teacher_id == user.id))

    def all_teachers(self):
        """Asosiy o'qituvchi birinchi, keyin qolganlari."""
        others = self.co_teachers.exclude(pk=self.teacher_id).order_by("last_name", "username")
        return ([self.teacher] if self.teacher else []) + list(others)

    def general_teachers(self):
        """Hech kimning guruhiga kirmagan talabalar bilan ishlaydiganlar: guruhlar bo'linmagan bo'lsa hamma, bo'lingan bo'lsa asosiy o'qituvchi."""
        everyone = self.all_teachers()
        return [u for u in (everyone[:1] if self.groups_divided and self.teacher else everyone) if u.is_active]

    def drop_former_teachers(self):
        """Kursdan ketgan o'qituvchi guruhda qolib, talabalarni ko'rib yurmasin."""
        StudentGroup.teachers.through.objects.filter(studentgroup__course=self).exclude(
            user__in=[u.pk for u in self.all_teachers()]).delete()

    def save(self, *args, **kwargs):
        existed = self.pk is not None
        super().save(*args, **kwargs)
        if existed:
            self.drop_former_teachers()

    @property
    def open_trial(self):
        """Hozir hammaga ochiq turgan sinov darsi yoki None."""
        topic = self.trial_topic if self.is_public and self.trial_topic_id else None
        return topic if topic and topic.is_open else None

    @property
    def pretest(self):
        return self.quizzes.filter(kind="pretest").first()

    @property
    def final_assignment(self):
        return self.assignments.filter(kind="final").first()


class Competency(BilingualModel):
    """Kurs kompetensiyasi — test savollari shu kompetensiyaga bog'lanadi (o'sishni o'lchash uchun)."""

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="competencies")
    name = BilingualCharField("Kompetensiya", max_length=120)
    name_ru = models.CharField("Kompetensiya (ruscha)", max_length=120, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["course", "name"], name="unique_competency_per_course")]
        verbose_name = "Kompetensiya"
        verbose_name_plural = "Kompetensiyalar"

    def __str__(self):
        return self.name


class TrashItem(models.Model):
    """Savatga tushgan modul, mavzu, test, topshiriq yoki savol (courses/trash.py). Unga tegishli hamma yozuv `trash` maydoni bilan
    shunga bog'lanadi: qaytarilganda bog'lanish uziladi, muddati o'tib shu qator o'chirilganda ular ham natijalari bilan o'chadi."""

    class Kind(models.TextChoices):
        MODULE = "module", "Modul"
        TOPIC = "topic", "Mavzu"
        QUIZ = "quiz", "Test"
        ASSIGNMENT = "assignment", "Topshiriq"
        QUESTION = "question", "Savol"

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="trash")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    title = models.CharField(max_length=200)
    deleted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    deleted_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-deleted_at", "-id"]

    get_kind_display = display("kind")


def trash_key():
    return models.ForeignKey("courses.TrashItem", null=True, blank=True, editable=False, on_delete=models.CASCADE, related_name="+")


class Module(BilingualModel):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="modules")
    title = BilingualCharField("Nomi", max_length=200)
    title_ru = models.CharField("Nomi (ruscha)", max_length=200, blank=True)
    description = BilingualTextField("Tavsif", blank=True)
    description_ru = models.TextField("Tavsif (ruscha)", blank=True)
    order = models.PositiveSmallIntegerField("Tartib raqami", default=0, help_text="0 — oxiriga qo'shiladi")
    start_date = models.DateField("Boshlanish sanasi (ixtiyoriy)", null=True, blank=True)
    end_date = models.DateField("Tugash sanasi (ixtiyoriy)", null=True, blank=True)
    trash = trash_key()

    objects = kept("trash")
    everything = models.Manager()

    class Meta:
        ordering = ["course", "order", "id"]
        verbose_name = "Modul"
        verbose_name_plural = "Modullar"

    def __str__(self):
        return f"{self.course.title} — {self.title}"

    def get_absolute_url(self):
        return self.course.get_absolute_url() + f"#modul-{self.pk}"


class Topic(BilingualModel):
    module = models.ForeignKey(Module, on_delete=models.CASCADE, related_name="topics")
    title = BilingualCharField("Sarlavha", max_length=200)
    title_ru = models.CharField("Sarlavha (ruscha)", max_length=200, blank=True)
    order = models.PositiveSmallIntegerField("Tartib raqami", default=0, help_text="0 — oxiriga qo'shiladi")
    content = BilingualTextField("Matn", blank=True)
    content_ru = models.TextField("Matn (ruscha)", blank=True)
    # Video va fayllarda ham shu qoida, lekin butun to'plam bo'yicha: sahifalarda shown_video_url, shown_video_file va shown_files ishlatiladi
    video_url = models.URLField("Video havola (YouTube)", blank=True)
    video_url_ru = models.URLField("Video havola (YouTube, ruscha)", blank=True)
    video_file = models.FileField("Video fayl (mp4)", upload_to="topic_videos/", blank=True)
    video_file_ru = models.FileField("Video fayl (mp4, ruscha)", upload_to="topic_videos/", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Talabalarga ochiladigan payt: bo'sh — qoralama, kelajakda — belgilangan vaqtda o'zi ochiladi (courses/publishing.py)
    publish_at = models.DateTimeField("Ochilish vaqti", null=True, blank=True, default=timezone.now, editable=False)
    announced = models.BooleanField(default=True, editable=False)       # talabalarga «Yangi dars» xabari yuborilgan
    trash = trash_key()

    objects = kept("trash", queryset=TopicQuerySet)
    everything = models.Manager()

    class Meta:
        ordering = ["module", "order", "id"]
        verbose_name = "Mavzu"
        verbose_name_plural = "Mavzular"

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("courses:topic_detail", args=[self.pk])

    @property
    def is_open(self):
        """Talabalarga ko'rinadimi: savatda emas, qoralama emas va ochilish vaqti kelgan."""
        return self.trash_id is None and self.publish_at is not None and self.publish_at <= timezone.now()

    @property
    def is_draft(self):
        return self.publish_at is None

    @property
    def _video(self):
        """(havola, fayl): sayt tilidagisi, u bo'lmasa boshqa tildagisi. Ikki tildagi video aralashib chiqmaydi."""
        uz, ru = (self.video_url, self.video_file), (self.video_url_ru, self.video_file_ru)
        first, second = (ru, uz) if language() == RU else (uz, ru)
        return first if any(first) else second

    @property
    def shown_video_url(self):
        return self._video[0]

    @property
    def shown_video_file(self):
        return self._video[1]

    @property
    def shown_files(self):
        """Sayt tilidagi fayllar, bittasi ham bo'lmasa — boshqa tildagilari."""
        files = list(self.files.all())
        return [f for f in files if f.language == language()] or files

    @property
    def has_material(self):
        """O'qiladigan yoki ko'riladigan narsa bormi: matn, video yoki fayl, istalgan tilda."""
        return bool(self.content or any(self._video) or self.files.all())

    @property
    def embed_url(self):
        """YouTube havolasini platforma ichida ochiladigan (iframe) ko'rinishga o'tkazadi."""
        if not self.shown_video_url:
            return ""
        parsed = urlparse(self.shown_video_url)
        host, video_id = parsed.netloc.lower(), ""
        if "youtu.be" in host:
            video_id = parsed.path.strip("/")
        elif "youtube.com" in host:
            video_id = parse_qs(parsed.query).get("v", [""])[0]
            if not video_id and parsed.path.startswith("/embed/"):
                video_id = parsed.path.split("/embed/")[1]
        return f"https://www.youtube.com/embed/{video_id}" if video_id else ""


class TopicFile(models.Model):
    """Mavzuga biriktirilgan yuklab olinadigan fayl (bitta mavzuda bir nechta bo'lishi mumkin)."""

    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="files")
    file = models.FileField("Fayl", upload_to="topics/")
    language = models.CharField("Tili", max_length=2, choices=[(UZ, "O'zbekcha"), (RU, "Ruscha")], default=UZ)
    name = models.CharField("Nomi", max_length=255, blank=True)
    size = models.PositiveBigIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["id"]
        verbose_name = "Mavzu fayli"
        verbose_name_plural = "Mavzu fayllari"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self.file and not self.file._committed:       # yangi yuklangan: asl nomi va hajmi saqlanadi
            self.name = (self.name or self.file.name.rsplit("/", 1)[-1])[:255]
            self.size = self.file.size
        super().save(*args, **kwargs)

    GROUPS = {"pdf": "pdf", "doc": "doc", "docx": "doc", "odt": "doc", "rtf": "doc", "xls": "sheet", "xlsx": "sheet", "csv": "sheet", "ods": "sheet",
              "ppt": "slides", "pptx": "slides", "odp": "slides", "zip": "archive", "rar": "archive", "7z": "archive", "gz": "archive", "tar": "archive",
              "py": "code", "js": "code", "html": "code", "css": "code", "java": "code", "cpp": "code", "c": "code", "cs": "code", "php": "code",
              "sql": "code", "json": "code", "ipynb": "code"}

    @property
    def extension(self):
        """Belgida ko'rinadigan kengaytma: «PDF»; g'alati uzun bo'lsa — bo'sh."""
        ext = self.name.rsplit(".", 1)[-1] if "." in self.name else ""
        return ext.upper() if len(ext) <= 5 else ""

    @property
    def group(self):
        """Belgi rangi uchun fayl turi."""
        return self.GROUPS.get(self.extension.lower(), "other")


class TopicOpening(models.Model):
    """Talaba mavzuni birinchi marta ochgan payt — topshiriq muddati shundan hisoblanadi."""

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="topic_openings")
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="openings")
    opened_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["student", "topic"], name="one_opening_per_topic")]


class StudentGroup(models.Model):
    """Kurs talabalarining guruhi. O'qituvchilari faqat Course.groups_divided yoqilganda cheklov bo'ladi."""

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="groups")
    name = models.CharField("Guruh nomi", max_length=80)
    teachers = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="student_groups")

    class Meta:
        ordering = ["name", "id"]
        constraints = [models.UniqueConstraint(fields=["course", "name"], name="unique_group_per_course")]
        verbose_name = "Guruh"
        verbose_name_plural = "Guruhlar"

    def __str__(self):
        return self.name

    def active_teachers(self):
        return list(self.teachers.filter(is_active=True, role__in=["teacher", "admin"]).order_by("last_name", "username"))


def _invite_token():
    return secrets.token_urlsafe(9)


class CourseInvite(models.Model):
    """Taklif havolasi (courses/invites.py). Har bir guruhga bittadan, group bo'sh bo'lsa — guruhsiz. Yangilansa, eski havola ishlamay qoladi."""

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="invites")
    group = models.ForeignKey(StudentGroup, null=True, blank=True, on_delete=models.CASCADE, related_name="invites")
    token = models.CharField(max_length=32, unique=True, default=_invite_token)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["course", "group"], name="one_invite_per_group"),
            models.UniqueConstraint(fields=["course"], condition=models.Q(group=None), name="one_invite_without_group"),
        ]

    def get_absolute_url(self):
        return reverse("courses:join", args=[self.token])


class EnrollmentQuerySet(models.QuerySet):
    def current(self):
        """Hozir kursda o'qiyotganlar: chiqarilgan va bloklanganlarsiz."""
        return self.filter(access=Enrollment.Access.OPEN)

    def in_groups_of(self, user):
        """Guruhlar bo'lingan kurslarda shu o'qituvchiga biriktirilgan talabalar."""
        return self.filter(course__groups_divided=True, group__in=StudentGroup.objects.filter(teachers=user))

    def in_staffed_groups(self):
        """Guruhlar bo'lingan kurslarda biror o'qituvchiga biriktirilgan talabalar."""
        staffed = StudentGroup.objects.filter(teachers__is_active=True, teachers__role__in=["teacher", "admin"])
        return self.filter(course__groups_divided=True, group__in=staffed)


class Enrollment(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "O'qimoqda"
        COMPLETED = "completed", "Yakunlagan"

    class Access(models.TextChoices):
        OPEN = "open", "Kursda"
        REMOVED = "removed", "Chiqarilgan"        # o'zi qayta yozila oladi
        BLOCKED = "blocked", "Bloklangan"         # faqat o'qituvchi yoki administrator qaytaradi

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="enrollments")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="enrollments")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    enrolled_at = models.DateTimeField("Yozilgan vaqti", auto_now_add=True)
    started_at = models.DateTimeField("O'qishni boshlagan vaqti", null=True, blank=True,
                                      help_text="Talaba birinchi marta biror faoliyat (mavzu, test, topshiriq) qilgan payt")
    last_activity_at = models.DateTimeField("Oxirgi faoliyat", null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    group = models.ForeignKey(StudentGroup, null=True, blank=True, on_delete=models.SET_NULL, related_name="enrollments", verbose_name="Guruh")
    # Chiqarilgan talabaning yozuvi o'chirilmaydi: ishi, bahosi va progressi qaytarilganda o'z joyida turadi
    access = models.CharField("Kursga kirishi", max_length=10, choices=Access.choices, default=Access.OPEN)
    access_reason = models.CharField("Sababi", max_length=500, blank=True)
    access_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    access_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = EnrollmentQuerySet.as_manager()

    @property
    def is_open(self):
        return self.access == self.Access.OPEN

    def set_access(self, access, by=None, reason=""):
        self.access, self.access_by, self.access_reason, self.access_at = access, by, reason, timezone.now()
        self.save(update_fields=["access", "access_by", "access_reason", "access_at"])

    def touch(self):
        """Talaba faoliyatini qayd etadi: birinchi faoliyat — kursni boshlagan payt."""
        now = timezone.now()
        fields = ["last_activity_at"]
        self.last_activity_at = now
        if self.started_at is None:
            self.started_at = now
            fields.append("started_at")
        self.save(update_fields=fields)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["course", "student"], name="one_enrollment_per_course")]
        ordering = ["-enrolled_at"]

    def __str__(self):
        return f"{self.student} → {self.course}"


class TopicProgress(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="topic_progress")
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="progress")
    completed_at = models.DateTimeField(auto_now_add=True)

    objects = kept("topic__trash")
    everything = models.Manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["student", "topic"], name="one_progress_per_topic")]


def _certificate_code():
    return uuid.uuid4().hex[:10].upper()


class Certificate(models.Model):
    enrollment = models.OneToOneField(Enrollment, on_delete=models.CASCADE, related_name="certificate")
    code = models.CharField(max_length=12, unique=True, default=_certificate_code)
    final_percent = models.FloatField(default=0)
    issued_at = models.DateTimeField(auto_now_add=True)

    def get_absolute_url(self):
        return reverse("courses:certificate", args=[self.code])


class AnnouncementQuerySet(models.QuerySet):
    def on_top(self):
        """Hozir kurs sahifasining tepasida turadiganlar."""
        return self.filter(models.Q(until=None) | models.Q(until__gte=timezone.localdate()))


class Announcement(models.Model):
    """O'qituvchining butun kursga yoki bitta guruhga e'loni. Talaba javob yoza olmaydi (courses/announcements.py)."""

    MAX_TEXT = 2000

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="announcements")
    # Guruh o'chirilsa e'loni ham o'chadi: aks holda u butun kursga ko'rinib qolardi
    group = models.ForeignKey(StudentGroup, null=True, blank=True, on_delete=models.CASCADE, related_name="announcements")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    text = models.TextField("E'lon matni", max_length=MAX_TEXT)
    until = models.DateField("Kurs sahifasida qaysi kungacha tursin", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    edited_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = AnnouncementQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "Kurs e'loni"
        verbose_name_plural = "Kurs e'lonlari"

    def __str__(self):
        return f"{self.course}: {self.text[:50]}"

    def get_absolute_url(self):
        return reverse("courses:announcements", args=[self.course.slug]) + f"#elon-{self.pk}"


class CourseReview(models.Model):
    """Kursni yakunlagan talabaning fikri: 1–5 baho va ixtiyoriy izoh. O'qituvchi va administrator kurs statistikasida ko'radi."""

    MAX_COMMENT = 1000

    enrollment = models.OneToOneField(Enrollment, on_delete=models.CASCADE, related_name="review")
    rating = models.PositiveSmallIntegerField("Baho")
    comment = models.TextField("Fikr", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        constraints = [models.CheckConstraint(condition=models.Q(rating__gte=1, rating__lte=5), name="review_rating_1_to_5")]
        verbose_name = "Kurs haqida fikr"
        verbose_name_plural = "Kurslar haqida fikrlar"

    def __str__(self):
        return f"{self.enrollment}: {self.rating}/5"
