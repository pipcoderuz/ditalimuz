import uuid
from calendar import monthrange
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from accounts.richtext import code_to_html, excerpt, to_html
from courses.live import ItemQuerySet, kept
from courses.models import trash_key
from design.bilingual import BilingualCharField, BilingualModel, BilingualTextField
from design.texts import display, tr

PLAGIARISM_HELP = "Talabalarning ishlari bir-biri bilan solishtiriladi. Yuborib bo'lingan ishlar ham tekshiriladi."

IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
MAX_SCORE = 100     # har bir test, topshiriq va savol 100 balldan baholanadi; max_score maydoni formada so'ralmaydi


class Quiz(BilingualModel):
    class Kind(models.TextChoices):
        PRETEST = "pretest", "Kirish testi (pre-test)"
        TOPIC = "topic", "Mavzu testi"
        MODULE = "module", "Modul testi"
        FINAL = "final", "Yakuniy test"

    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE, related_name="quizzes")
    module = models.ForeignKey("courses.Module", null=True, blank=True, on_delete=models.CASCADE, related_name="quizzes")
    topic = models.ForeignKey("courses.Topic", null=True, blank=True, on_delete=models.CASCADE, related_name="quizzes")
    kind = models.CharField("Turi", max_length=10, choices=Kind.choices, default=Kind.MODULE)
    title = BilingualCharField("Nomi", max_length=200)
    title_ru = models.CharField("Nomi (ruscha)", max_length=200, blank=True)
    description = BilingualTextField("Tavsif", blank=True)
    description_ru = models.TextField("Tavsif (ruscha)", blank=True)
    max_score = models.PositiveSmallIntegerField("Maksimal ball", default=100)
    pass_score = models.PositiveSmallIntegerField("O'tish uchun minimal ball", default=60)
    max_attempts = models.PositiveSmallIntegerField("Urinishlar soni", default=3, help_text="0 — cheksiz")
    time_limit_minutes = models.PositiveSmallIntegerField("Vaqt chegarasi (daqiqa)", null=True, blank=True)
    shuffle_questions = models.BooleanField("Savollarni aralashtirish", default=False, help_text="Har bir talabaga savollar har xil tartibda chiqadi.")
    shuffle_choices = models.BooleanField("Javob variantlarini aralashtirish", default=False,
                                          help_text="«Yuqoridagilarning hammasi» kabi variant bo'lsa, yoqmang.")
    required = models.BooleanField("Modulni tugatish uchun majburiy", default=True)
    order = models.PositiveSmallIntegerField("Tartib raqami", default=0, help_text="0 — oxiriga qo'shiladi")
    created_at = models.DateTimeField(auto_now_add=True)
    trash = trash_key()

    objects = kept("trash", queryset=ItemQuerySet)
    everything = models.Manager()

    class Meta:
        ordering = ["course", "order", "id"]
        verbose_name = "Test"
        verbose_name_plural = "Testlar"

    get_kind_display = display("kind")

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("assessments:quiz_detail", args=[self.pk])

    @property
    def total_points(self):
        return sum(q.points for q in self.questions.all())

    def attempts_allowed(self, student, extra=None):
        """Shu talaba necha marta topshira oladi (0 — cheksiz): testniki va o'qituvchi unga qo'shgani. extra — tayyor lug'at (extra_attempts)."""
        if not self.max_attempts:
            return 0
        if extra is None:
            extra = extra_attempts(quiz=self, student=student)
        return self.max_attempts + extra.get((student.pk, self.pk), 0)


class Difficulty(models.TextChoices):
    EASY = "easy", "Oson"
    MEDIUM = "medium", "O'rta"
    HARD = "hard", "Qiyin"


class Question(BilingualModel):
    """Savol yo bitta testniki (quiz), yo kurs bankiniki (bank). Bank savoli testga QuizDraw qoidasi orqali tasodifiy tushadi."""

    class Kind(models.TextChoices):
        SINGLE = "single", "Bitta to'g'ri javob"
        MULTIPLE = "multiple", "Bir nechta to'g'ri javob"
        SHORT = "short", "Qisqa javob yozish"
        MATCH = "match", "Juftlash"
        ORDER = "order", "Tartiblash"
        OUTPUT = "output", "Kod nima chiqaradi?"

    CHOOSE = (Kind.SINGLE, Kind.MULTIPLE)       # tayyor variantlardan tanlanadi
    WRITE = (Kind.SHORT, Kind.OUTPUT)           # javob klaviaturada yoziladi: variantlar — qabul qilinadigan javoblar, oddiy matn

    quiz = models.ForeignKey(Quiz, null=True, blank=True, on_delete=models.CASCADE, related_name="questions")
    bank = models.ForeignKey("courses.Course", null=True, blank=True, on_delete=models.CASCADE, related_name="bank_questions")
    topic = models.ForeignKey("courses.Topic", null=True, blank=True, on_delete=models.SET_NULL, related_name="bank_questions", verbose_name="Mavzu")
    difficulty = models.CharField("Qiyinligi", max_length=6, choices=Difficulty.choices, default=Difficulty.MEDIUM)
    archived = models.BooleanField(default=False)       # bankdan o'chirilgan, lekin talabalar javob bergan savol
    text = BilingualTextField("Savol")
    text_ru = models.TextField("Savol (ruscha)", blank=True)
    code_snippet = models.TextField("Kod parchasi (ixtiyoriy)", blank=True)
    code_language = models.CharField("Kod tili", max_length=20, default="python", blank=True)
    kind = models.CharField("Turi", max_length=10, choices=Kind.choices, default=Kind.SINGLE)
    case_sensitive = models.BooleanField("Katta va kichik harf farqlansin", default=False)      # faqat SHORT
    points = models.PositiveSmallIntegerField("Savol vazni", default=1)
    competency = models.ForeignKey(
        "courses.Competency", null=True, blank=True, on_delete=models.SET_NULL, related_name="questions", verbose_name="Kompetensiya"
    )
    is_bug_hunt = models.BooleanField("«Xatoni top» savoli", default=False, help_text="«Bug hunter» yutug'i uchun")
    explanation = BilingualTextField("Tushuntirish", blank=True)
    explanation_ru = models.TextField("Tushuntirish (ruscha)", blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["quiz", "order", "id"]
        constraints = [models.CheckConstraint(condition=Q(quiz__isnull=True) ^ Q(bank__isnull=True), name="question_in_quiz_or_bank")]

    get_difficulty_display = display("difficulty")
    get_kind_display = display("kind")

    def __str__(self):
        return excerpt(self.body, 12)

    @property
    def course(self):
        return self.quiz.course if self.quiz_id else self.bank

    @property
    def body(self):
        """Savolning to'liq HTML'i: matn, kod va rasmlar. Eski savollarda kod alohida ustunda turgan — matn ostiga qo'shiladi."""
        return to_html(self.text) + code_to_html(self.code_snippet, self.code_language)


class Choice(BilingualModel):
    """Savolning bitta qatori. Ma'nosi savol turiga bog'liq: tanlashda — variant, yozishda — qabul qilinadigan javob (oddiy matn),
    juftlashda — chap tomon (text) va uning jufti (match), tartiblashda — order bo'yicha to'g'ri tartibda turgan qator."""

    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="choices")
    text = BilingualTextField("Variant")
    text_ru = models.TextField("Variant (ruscha)", blank=True)
    match = BilingualCharField("Jufti", max_length=300, blank=True)
    match_ru = models.CharField("Jufti (ruscha)", max_length=300, blank=True)
    is_correct = models.BooleanField("To'g'ri", default=False)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]


class QuizDraw(models.Model):
    """«Shu mavzudan tasodifiy 10 ta»: test boshlanganda bankdan shu shartga mos savollar olinadi (assessments/bank.py)."""

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="draws")
    topic = models.ForeignKey("courses.Topic", null=True, blank=True, on_delete=models.CASCADE, related_name="+", verbose_name="Mavzu")
    competency = models.ForeignKey("courses.Competency", null=True, blank=True, on_delete=models.CASCADE, related_name="+", verbose_name="Kompetensiya")
    difficulty = models.CharField("Qiyinligi", max_length=6, choices=Difficulty.choices, blank=True)
    count = models.PositiveSmallIntegerField("Savollar soni", default=10, validators=[MinValueValidator(1), MaxValueValidator(100)])

    class Meta:
        ordering = ["id"]

    get_difficulty_display = display("difficulty")


class QuizSession(models.Model):
    """Talabaning boshlangan, hali yuborilmagan testi. Yuborilganda yoki vaqti tugaganda Attempt'ga aylanadi (assessments/sessions.py)."""

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="sessions")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quiz_sessions")
    started_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True, db_index=True)       # vaqt chegarasi yo'q testda bo'sh
    question_ids = models.JSONField(default=list)       # shu talabaga tushgan savollar, ko'rsatiladigan tartibda
    choice_order = models.JSONField(default=dict)       # {"savol id": [variant id, ...]}, aralashtirilgan savollarda
    answers = models.JSONField(default=dict)            # {"savol id": javob}, ko'rinishi: assessments/grading.py

    objects = kept("quiz__trash")
    everything = models.Manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["quiz", "student"], name="one_open_session_per_quiz")]


class PracticeAnswer(models.Model):
    """Xatolar ustida mashqdagi javob. Bahoga ta'sir qilmaydi (assessments/practice.py)."""

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="practice_answers")
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="practice_answers")
    selected_ids = models.JSONField(default=list)       # ko'rinishi savol turiga bog'liq: assessments/grading.py
    is_correct = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]


class Attempt(models.Model):
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="attempts")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="attempts")
    score = models.FloatField(default=0)
    percent = models.FloatField(default=0)
    passed = models.BooleanField(default=False)
    started_at = models.DateTimeField(default=timezone.now)
    submitted_at = models.DateTimeField(auto_now_add=True)
    duration_seconds = models.PositiveIntegerField(default=0)

    objects = kept("quiz__trash")
    everything = models.Manager()

    class Meta:
        ordering = ["-submitted_at", "-id"]

    def get_absolute_url(self):
        return reverse("assessments:attempt_result", args=[self.pk])


class AttemptAnswer(models.Model):
    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="answers")
    selected_ids = models.JSONField(default=list)       # ko'rinishi savol turiga bog'liq: assessments/grading.py
    is_correct = models.BooleanField(default=False)
    points_earned = models.FloatField(default=0)


def add_period(start, amount, unit):
    """start + 10 kun / 2 hafta / 1 oy. Oy — kalendar oyi: 31-yanvardan 1 oy keyin fevralning oxirgi kuni."""
    if unit != Assignment.DueUnit.MONTH:
        return start + timedelta(days=amount * (7 if unit == Assignment.DueUnit.WEEK else 1))
    start = timezone.localtime(start)
    years, month = divmod(start.month - 1 + amount, 12)
    year, month = start.year + years, month + 1
    return start.replace(year=year, month=month, day=min(start.day, monthrange(year, month)[1]))


class Assignment(BilingualModel):
    class Kind(models.TextChoices):
        TOPIC = "topic", "Mavzu topshirig'i"
        MODULE = "module", "Modul topshirig'i"
        FINAL = "final", "Yakuniy loyiha"

    class DueUnit(models.TextChoices):
        DAY = "day", "kun"
        WEEK = "week", "hafta"
        MONTH = "month", "oy"

    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE, related_name="assignments")
    module = models.ForeignKey("courses.Module", null=True, blank=True, on_delete=models.CASCADE, related_name="assignments")
    topic = models.ForeignKey("courses.Topic", null=True, blank=True, on_delete=models.CASCADE, related_name="assignments")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.MODULE)
    title = BilingualCharField("Nomi", max_length=200)
    title_ru = models.CharField("Nomi (ruscha)", max_length=200, blank=True)
    description = BilingualTextField("Topshiriq sharti")
    description_ru = models.TextField("Topshiriq sharti (ruscha)", blank=True)
    # Ixtiyoriy namunaviy javob: faqat o'qituvchiga, baholash paytida ko'rinadi (fayllari — key_files)
    answer_key = models.TextField("To'g'ri javob (faqat o'qituvchiga)", blank=True)
    max_score = models.PositiveSmallIntegerField("Maksimal ball", default=100, help_text="Rubrika mezonlari yig'indisidan avtomatik hisoblanadi")
    pass_score = models.PositiveSmallIntegerField("O'tish uchun minimal ball", default=60)
    due_date = models.DateField("Topshirish muddati", null=True, blank=True)
    # Mavzu topshirig'ida: talaba mavzuni ochgan paytdan boshlab (1 kun, 10 kun, 1 oy…)
    due_amount = models.PositiveSmallIntegerField("Muddat", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(1000)])
    due_unit = models.CharField("Muddat birligi", max_length=5, choices=DueUnit.choices, default=DueUnit.DAY)
    required = models.BooleanField("Modulni tugatish uchun majburiy", default=True)
    check_plagiarism = models.BooleanField("Plagiatga tekshirish", default=False, help_text=PLAGIARISM_HELP)
    created_at = models.DateTimeField(auto_now_add=True)
    trash = trash_key()

    objects = kept("trash", queryset=ItemQuerySet)
    everything = models.Manager()

    class Meta:
        ordering = ["course", "id"]
        verbose_name = "Topshiriq"
        verbose_name_plural = "Topshiriqlar"

    get_kind_display = display("kind")

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("assessments:assignment_detail", args=[self.pk])

    @property
    def effective_due(self):
        """Hamma uchun bir xil sana (nisbiy muddat berilmaganda): o'zining sanasi, bo'lmasa modul, bo'lmasa kurs tugash sanasi. Hech biri bo'lmasa — None (muddatsiz)."""
        if self.due_date:
            return self.due_date
        module = self.module or (self.topic.module if self.topic_id else None)
        return (module.end_date if module and module.end_date else None) or self.course.end_date

    @property
    def due_label(self):
        """«10 kun», «1 oy» — mavzu ochilgandan keyin beriladigan muddat."""
        return f"{self.due_amount} {tr(self.get_due_unit_display(), n=self.due_amount)}" if self.due_amount else ""

    def due_at(self, student, extended=None):
        """Shu talaba uchun muddat tugaydigan payt yoki None (muddatsiz yoki mavzu hali ochilmagan).

        O'qituvchi shu talabaga muddatni uzaytirgan bo'lsa — o'sha payt. extended — tayyor lug'at (extended_dues), berilmasa bazadan olinadi."""
        due = self._common_due(student)
        if due is None or student is None:
            return due
        if extended is None:
            extended = extended_dues(assignment=self, student=student)
        return max(due, extended.get((student.pk, self.pk), due))

    def _common_due(self, student):
        """Hamma uchun qoida bo'yicha muddat. Talaba mavzuni ochgandan keyin qo'shilgan topshiriqda hisob topshiriq qo'shilgan paytdan boshlanadi."""
        if self.due_amount and self.topic_id:
            opening = self.topic.openings.filter(student=student).first()
            return add_period(max(opening.opened_at, self.created_at), self.due_amount, self.due_unit) if opening else None
        due = self.effective_due
        return timezone.make_aware(datetime.combine(due, time.max)) if due else None

    def recalc_max_score(self):
        self.max_score = sum(c.max_score for c in self.criteria.all())
        self.save(update_fields=["max_score"])


class Extension(models.Model):
    """Bitta talabaga berilgan imkoniyat: topshiriqda uzaytirilgan muddat, testda qo'shimcha urinishlar. Baholash oynasida beriladi."""

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="extensions")
    assignment = models.ForeignKey(Assignment, null=True, blank=True, on_delete=models.CASCADE, related_name="extensions")
    quiz = models.ForeignKey(Quiz, null=True, blank=True, on_delete=models.CASCADE, related_name="extensions")
    due_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    given_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["student", "assignment"], name="one_extension_per_assignment"),
            models.UniqueConstraint(fields=["student", "quiz"], name="one_extension_per_quiz"),
            models.CheckConstraint(condition=Q(quiz__isnull=True) ^ Q(assignment__isnull=True), name="extension_of_quiz_or_assignment"),
        ]


def extended_dues(**where):
    """{(talaba_id, topshiriq_id): uzaytirilgan muddat}. Ro'yxat sahifalarida bir marta olinadi."""
    return {(s, a): due for s, a, due in Extension.objects.filter(due_at__isnull=False, **where).values_list("student", "assignment", "due_at")}


def extra_attempts(**where):
    """{(talaba_id, test_id): qo'shilgan urinishlar soni}"""
    return {(s, q): n for s, q, n in Extension.objects.filter(quiz__isnull=False, attempts__gt=0, **where).values_list("student", "quiz", "attempts")}


class RubricCriterion(BilingualModel):
    """Rubrika mezoni: masalan «To'g'ri ishlashi» — 40 ball."""

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="criteria")
    name = BilingualCharField("Mezon", max_length=150)
    name_ru = models.CharField("Mezon (ruscha)", max_length=150, blank=True)
    description = BilingualCharField("Izoh", max_length=300, blank=True)
    description_ru = models.CharField("Izoh (ruscha)", max_length=300, blank=True)
    max_score = models.PositiveSmallIntegerField("Maksimal ball")

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.name} ({self.max_score})"


class Submission(models.Model):
    class Method(models.TextChoices):
        ZIP = "zip", "ZIP fayl yuklash"
        GITHUB = "github", "GitHub repozitori havolasi"
        CHAT = "chat", "Chatdan yuborilgan"       # eski ishlar: endi chatdan ish topshirilmaydi
        ANSWER = "answer", "Dars sahifasidan yuborilgan"

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Tekshirilmoqda"
        GRADED = "graded", "Baholangan"

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="submissions")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="submissions")
    method = models.CharField("Usul", max_length=10, choices=Method.choices, default=Method.ZIP)
    zip_file = models.FileField("ZIP fayl", upload_to="submissions/%Y/%m/", blank=True)
    github_url = models.URLField("GitHub havolasi", blank=True)
    comment = models.TextField("Izoh", blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    is_late = models.BooleanField(default=False)
    snapshot_error = models.CharField(max_length=300, blank=True)

    # plagiat nazorati uchun
    zip_size = models.PositiveBigIntegerField(default=0)
    zip_sha256 = models.CharField(max_length=64, blank=True)

    # baholash
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED)
    total_score = models.FloatField(null=True, blank=True)
    percent = models.FloatField(null=True, blank=True)
    passed = models.BooleanField(null=True, blank=True)
    graded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    graded_at = models.DateTimeField(null=True, blank=True)
    teacher_comment = models.TextField(blank=True)

    objects = kept("assignment__trash")
    everything = models.Manager()

    class Meta:
        ordering = ["-submitted_at", "-id"]

    get_method_display = display("method")

    def __str__(self):
        return f"{self.student} — {self.assignment}"

    def all_files(self):
        """Javob fayllari; eski ishlarda chatdan yuborilganlari ham."""
        return [*self.files.all(), *(a for m in self.chat_messages.prefetch_related("attachments") for a in m.attachments.all())]

    def get_absolute_url(self):
        return reverse("assessments:submission_detail", args=[self.pk])


class SubmissionScore(models.Model):
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="scores")
    criterion = models.ForeignKey(RubricCriterion, on_delete=models.CASCADE, related_name="+")
    score = models.PositiveSmallIntegerField(default=0)
    comment = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["submission", "criterion"], name="one_score_per_criterion")]
        ordering = ["criterion_id"]

    @property
    def lost(self):
        """Shu mezondan yo'qotilgan ball."""
        return self.criterion.max_score - self.score


class CodeCheck(models.Model):
    """Topshiriq kodini testlar bilan avtomatik baholash sozlamasi (assessments/autocheck.py)."""

    class Language(models.TextChoices):
        PYTHON = "python", "Python"
        JAVASCRIPT = "javascript", "JavaScript"
        CPP = "cpp", "C++"
        JAVA = "java", "Java"

    assignment = models.OneToOneField(Assignment, on_delete=models.CASCADE, related_name="code_check")
    enabled = models.BooleanField("Avtomatik tekshirish yoqilgan", default=True)
    language = models.CharField("Dasturlash tili", max_length=12, choices=Language.choices, default=Language.PYTHON)
    time_limit = models.PositiveSmallIntegerField("Har bir test uchun vaqt (soniya)", default=2, validators=[MinValueValidator(1), MaxValueValidator(10)])
    auto_publish = models.BooleanField("Bahoni tizim darhol qo'ysin", default=True)


class CodeTest(models.Model):
    check_config = models.ForeignKey(CodeCheck, on_delete=models.CASCADE, related_name="tests")
    stdin = models.TextField("Kiritiladigan ma'lumot", blank=True, max_length=20_000)
    code = models.TextField("Qo'shimcha kod", blank=True, max_length=5_000)
    expected = models.TextField("Kutilgan natija", max_length=20_000)
    weight = models.PositiveSmallIntegerField("Vazni", default=1, validators=[MinValueValidator(1), MaxValueValidator(100)])
    is_open = models.BooleanField("Talabaga ko'rinadi", default=False)

    class Meta:
        ordering = ["id"]


class CodeRun(models.Model):
    """Bitta ishning oxirgi avtomatik tekshiruvi; navbat ham shu jadvalda."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Navbatda"
        RUNNING = "running", "Tekshirilmoqda"
        DONE = "done", "Tekshirildi"
        FAILED = "failed", "Tekshirib bo'lmadi"

    submission = models.OneToOneField(Submission, on_delete=models.CASCADE, related_name="code_run")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED, db_index=True)
    queued_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    tries = models.PositiveSmallIntegerField(default=0)
    percent = models.FloatField(null=True, blank=True)
    results = models.JSONField(default=list, blank=True)
    build_error = models.TextField(blank=True)
    note = models.CharField(max_length=10, blank=True)


class CodeTrial(models.Model):
    """Talaba topshirishdan oldin kodini ochiq misollarda sinab ko'rishi (assessments/trials.py). Baho emas, faqat oxirgisi saqlanadi."""

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="code_trials")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="code_trials")
    files = models.JSONField(default=dict)              # {yo'l: matn}; tekshirilgach bo'shatiladi
    entry = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=CodeRun.Status.choices, default=CodeRun.Status.QUEUED, db_index=True)
    queued_at = models.DateTimeField(default=timezone.now)
    results = models.JSONField(default=list)
    build_error = models.TextField(blank=True)
    note = models.CharField(max_length=10, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["assignment", "student"], name="one_trial_per_student")]


class CodeRunner(models.Model):
    """Tekshiruvchi jarayon tirikligi va serverda bor tillar (bitta qator)."""

    seen_at = models.DateTimeField()
    languages = models.JSONField(default=list)


class ReviewComment(models.Model):
    """Code review: aniq fayl va qatorlarga izoh."""

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="review_comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    file_path = models.CharField("Fayl", max_length=300)
    line_start = models.PositiveIntegerField("Qator (dan)")
    line_end = models.PositiveIntegerField("Qator (gacha)", null=True, blank=True)
    text = models.TextField("Izoh")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["file_path", "line_start", "id"]


class SavedComment(models.Model):
    """O'qituvchining baholashda bir bosishda qo'yiladigan tayyor izohi. Faqat o'ziga ko'rinadi, hamma kurslarida ishlaydi."""

    LIMIT = 30

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_comments")
    text = models.TextField("Izoh")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]          # tartibi o'zgarmaydi: klaviaturadagi raqami yodda qoladi


class PlagiarismFlag(models.Model):
    """Ikki talabaning o'xshash ishi: topshiriqda submission_a/b, ochiq savolda answer_a/b to'ldiriladi (assessments/plagiarism.py)."""

    class Status(models.TextChoices):
        OPEN = "open", "Ko'rib chiqilmagan"
        DISMISSED = "dismissed", "Asossiz (yopildi)"
        CONFIRMED = "confirmed", "Tasdiqlandi"

    assignment = models.ForeignKey(Assignment, null=True, blank=True, on_delete=models.CASCADE, related_name="plagiarism_flags")
    submission_a = models.ForeignKey(Submission, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    submission_b = models.ForeignKey(Submission, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    question = models.ForeignKey("OpenQuestion", null=True, blank=True, on_delete=models.CASCADE, related_name="plagiarism_flags")
    answer_a = models.ForeignKey("OpenAnswer", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    answer_b = models.ForeignKey("OpenAnswer", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    score = models.FloatField()
    details = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = kept("assignment__trash", "question__trash")
    everything = models.Manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["submission_a", "submission_b"], name="unique_plagiarism_pair"),
            models.UniqueConstraint(fields=["answer_a", "answer_b"], name="unique_plagiarism_answer_pair"),
        ]
        ordering = ["-score", "-created_at"]

    get_status_display = display("status")

    @property
    def item(self):
        return self.assignment or self.question

    @property
    def works(self):
        return (self.submission_a, self.submission_b) if self.assignment_id else (self.answer_a, self.answer_b)


class OpenQuestion(BilingualModel):
    """Mavzudagi ochiq savol: talaba matn bilan javob beradi, o'qituvchi qo'lda baholaydi."""

    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE, related_name="open_questions")
    topic = models.ForeignKey("courses.Topic", on_delete=models.CASCADE, related_name="open_questions")
    text = BilingualTextField("Savol")
    text_ru = models.TextField("Savol (ruscha)", blank=True)
    # Ixtiyoriy namunaviy javob: faqat o'qituvchiga, baholash paytida ko'rinadi (fayllari — key_files)
    answer_key = models.TextField("To'g'ri javob (faqat o'qituvchiga)", blank=True)
    max_score = models.PositiveSmallIntegerField("Maksimal ball", default=100)
    pass_score = models.PositiveSmallIntegerField("O'tish uchun minimal ball", default=60)
    required = models.BooleanField("Mavzuni tugatish uchun majburiy", default=True)
    check_plagiarism = models.BooleanField("Plagiatga tekshirish", default=False, help_text=PLAGIARISM_HELP)
    order = models.PositiveSmallIntegerField("Tartib raqami", default=0, help_text="0 — oxiriga qo'shiladi")
    created_at = models.DateTimeField(auto_now_add=True)
    trash = trash_key()

    objects = kept("trash", queryset=ItemQuerySet)
    everything = models.Manager()

    class Meta:
        ordering = ["topic", "order", "id"]
        verbose_name = "Ochiq savol"
        verbose_name_plural = "Ochiq savollar"

    def __str__(self):
        return excerpt(self.text, 12)


class OpenAnswer(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Tekshirilmoqda"
        GRADED = "graded", "Baholangan"

    question = models.ForeignKey(OpenQuestion, on_delete=models.CASCADE, related_name="answers")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="open_answers")
    text = models.TextField("Javob")
    submitted_at = models.DateTimeField(default=timezone.now)      # yuborilgan yoki talaba oxirgi marta o'zgartirgan payt
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED)
    score = models.FloatField(null=True, blank=True)
    passed = models.BooleanField(null=True, blank=True)
    feedback = models.TextField(blank=True)
    graded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    graded_at = models.DateTimeField(null=True, blank=True)

    objects = kept("question__trash")
    everything = models.Manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["question", "student"], name="one_answer_per_student")]
        ordering = ["-submitted_at"]

    def all_files(self):
        """Javob fayllari. Avval chatdan yuborilgan fayllar javob matnining ichida havola bo'lib turadi."""
        return list(self.files.all())


class WorkFingerprint(models.Model):
    """Ishning solishtirish uchun tayyorlangan izi. Faqat plagiat tekshiruvi yoqilgan savol va topshiriqlarda saqlanadi."""

    submission = models.OneToOneField(Submission, null=True, blank=True, on_delete=models.CASCADE, related_name="fingerprint")
    answer = models.OneToOneField(OpenAnswer, null=True, blank=True, on_delete=models.CASCADE, related_name="fingerprint")
    data = models.JSONField(default=dict)
    comparable = models.BooleanField(default=True)      # False — juda qisqa yoki matni o'qilmaydi (rasm, PDF)


def _answer_path(instance, filename):
    # Asl nom va kengaytma manzilda bo'lmaydi: yuborilgan .html sayt sahifasi bo'lib ochilmasin
    return f"javoblar/{timezone.localdate():%Y/%m}/{uuid.uuid4().hex}"


class AnswerFile(models.Model):
    """Javobga biriktirilgan fayl: talabaning ishida (submission yoki answer) yoki o'qituvchining namunaviy javobida
    (assignment yoki question) — to'rttasidan bittasi to'ldiriladi. Faqat assessments:answer_file orqali beriladi."""

    submission = models.ForeignKey(Submission, null=True, blank=True, on_delete=models.CASCADE, related_name="files")
    answer = models.ForeignKey(OpenAnswer, null=True, blank=True, on_delete=models.CASCADE, related_name="files")
    assignment = models.ForeignKey(Assignment, null=True, blank=True, on_delete=models.CASCADE, related_name="key_files")
    question = models.ForeignKey(OpenQuestion, null=True, blank=True, on_delete=models.CASCADE, related_name="key_files")
    file = models.FileField("Fayl", upload_to=_answer_path)
    name = models.CharField("Nomi", max_length=255)
    size = models.PositiveBigIntegerField(default=0)

    class Meta:
        ordering = ["id"]
        verbose_name = "Javob fayli"
        verbose_name_plural = "Javob fayllari"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("assessments:answer_file", args=[self.pk])

    @property
    def extension(self):
        return self.name.rsplit(".", 1)[-1].lower() if "." in self.name else ""

    @property
    def image_type(self):
        return IMAGE_TYPES.get(self.extension, "")


class GradeChange(models.Model):
    """Baho tarixi: kim, qachon va nima uchun qo'ygan. Baholash oynasida ko'rinadi, o'zgartirilmaydi."""

    class Reason(models.TextChoices):
        MANUAL = "manual", "O'qituvchi baholadi"
        AUTO = "auto", "Avtomatik tekshiruv"
        REGRADE = "regrade", "Javob kaliti tuzatildi"

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="grade_changes")
    quiz = models.ForeignKey(Quiz, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    assignment = models.ForeignKey(Assignment, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    question = models.ForeignKey(OpenQuestion, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    old = models.FloatField(null=True, blank=True)       # bo'sh — birinchi baho
    new = models.FloatField()
    reason = models.CharField(max_length=10, choices=Reason.choices, default=Reason.MANUAL)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-at", "-id"]

    get_reason_display = display("reason")
