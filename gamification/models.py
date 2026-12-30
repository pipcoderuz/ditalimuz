import uuid

from django.conf import settings
from django.db import models

from design.bilingual import BilingualCharField, BilingualModel, lazy_field
from design.texts import get_text, lazy_text

BADGES = {
    "perfect_score": {"title": "Perfect score", "icon": "🏆", "desc": "Testni 100% to'g'ri yechdi"},
    "fast_coder": {"title": "Fast coder", "icon": "⚡", "desc": "Loyihani muddatidan oldin topshirdi"},
    "bug_hunter": {"title": "Bug hunter", "icon": "🐞", "desc": "Xatolarni tez va aniq topdi"},
    "first_step": {"title": "Birinchi qadam", "icon": "👣", "desc": "Birinchi mavzuni tugatdi"},
    "graduate": {"title": "Kurs bitiruvchisi", "icon": "🎓", "desc": "Kursni muvaffaqiyatli yakunladi"},
}


def badge_info(code):
    """Yutuqning belgisi, nomi va izohi (nom va izohni admin «Yozuvlar» bo'limida o'zgartiradi)."""
    if code not in BADGES:
        return {"title": code, "icon": "⭐", "desc": ""}
    return {"icon": BADGES[code]["icon"], "title": get_text(f"badge.{code}"), "desc": get_text(f"badge.{code}_desc")}


def _own_code():
    return f"own-{uuid.uuid4().hex[:12]}"


class CourseAchievements(models.Model):
    """Kursda yutuqlar umuman bormi. Yozuv bo'lmasa — bor."""

    course = models.OneToOneField("courses.Course", on_delete=models.CASCADE, related_name="achievement_settings")
    enabled = models.BooleanField(default=True)


class Achievement(BilingualModel):
    """Kurs yutug'i: qaysi natija uchun berilishini kurs muallifi belgilaydi. Shartlar gamification/rules.py da tekshiriladi."""

    class Rule(models.TextChoices):
        QUIZ_SCORE = "quiz_score", "Test natijasi"
        WORK_SCORE = "work_score", "Topshiriq bahosi"
        TOPIC_SCORE = "topic_score", "Mavzuning o'rtacha bali"
        COURSE_SCORE = "course_score", "Kursning umumiy bali"
        TOPICS_DONE = "topics_done", "Tugatilgan mavzular soni"
        EARLY = "early", "Topshiriqni muddatidan oldin topshirish"
        BUG_HUNT = "bug_hunt", "«Xatoni top» savollarini tez va xatosiz yechish"
        COURSE_DONE = "course_done", "Kursni yakunlash"

    # shart qaysi elementga tegishli bo'lishi mumkin: {shart: maydon}
    TARGETS = {Rule.QUIZ_SCORE: "quiz", Rule.WORK_SCORE: "assignment", Rule.EARLY: "assignment", Rule.TOPIC_SCORE: "topic"}
    SCORE_RULES = (Rule.QUIZ_SCORE, Rule.WORK_SCORE, Rule.TOPIC_SCORE, Rule.COURSE_SCORE)
    COUNT_RULES = (Rule.TOPICS_DONE, Rule.EARLY)

    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE, related_name="achievements")
    code = models.CharField(max_length=30, default=_own_code, editable=False)
    icon = models.CharField("Belgisi", max_length=16, default="⭐")
    # tayyor to'plamdagi yutuqda bo'sh turadi: nomi va izohi «Yozuvlar»dan, talabaning tilida olinadi
    title = BilingualCharField("Nomi", max_length=80, blank=True)
    title_ru = models.CharField("Nomi (ruscha)", max_length=80, blank=True)
    description = BilingualCharField("Qisqa izoh (ixtiyoriy)", max_length=200, blank=True)
    description_ru = models.CharField("Qisqa izoh (ixtiyoriy) (ruscha)", max_length=200, blank=True)
    rule = models.CharField("Nima uchun beriladi", max_length=20, choices=Rule.choices, default=Rule.QUIZ_SCORE)
    value = models.PositiveSmallIntegerField(default=0)
    # faqat bitta test/topshiriq/mavzu uchun. O'sha element o'chirilsa, yutuq «istalgan»ga aylanib ketmaydi, berilmay turadi
    specific = models.BooleanField(default=False, editable=False)
    quiz = models.ForeignKey("assessments.Quiz", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Qaysi test")
    assignment = models.ForeignKey("assessments.Assignment", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Qaysi topshiriq")
    topic = models.ForeignKey("courses.Topic", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Qaysi mavzu")
    is_active = models.BooleanField("Talabalarga berilsin", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["course", "code"], name="one_achievement_code_per_course")]
        verbose_name = "Kurs yutug'i"
        verbose_name_plural = "Kurs yutuqlari"

    def __str__(self):
        return self.info["title"]

    @property
    def target(self):
        name = self.TARGETS.get(self.rule)
        found = getattr(self, name) if name else None
        return None if found and found.trash_id else found       # savatdagi test yoki mavzu

    @property
    def broken(self):
        """Tanlangan test, topshiriq yoki mavzu keyin o'chirilgan (savatda turgani ham)."""
        return self.specific and self.target is None

    @property
    def condition(self):
        """Shartning talabaga tushunarli ifodasi."""
        target = self.target
        key = f"ach.shart_{self.rule}" + ("_bitta" if target else "")
        return get_text(key, n=self.value, nomi=target.title if target else "")

    @property
    def info(self):
        standard = badge_info(self.code) if self.code in BADGES else {"title": "", "desc": ""}
        return {"icon": self.icon, "title": self.title or standard["title"], "desc": self.description or standard["desc"]}

    @property
    def notice_title(self):
        """Bildirishnoma uchun: tayyor yutuq nomi har oluvchiga o'z tilida boradi."""
        return lazy_field(self) if self.title else lazy_text(f"badge.{self.code}") if self.code in BADGES else ""


# UserBadge.info uchun birga o'qiladigan jadvallar
BADGE_LINKS = ("achievement__quiz", "achievement__assignment", "achievement__topic")


class UserBadge(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="badges")
    code = models.CharField(max_length=30)
    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE, related_name="+")
    achievement = models.ForeignKey(Achievement, null=True, blank=True, on_delete=models.CASCADE, related_name="holders")
    awarded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "code", "course"], name="one_badge_per_course")]
        ordering = ["-awarded_at"]

    @property
    def info(self):
        if not self.achievement_id:
            return badge_info(self.code)
        info = self.achievement.info
        return {**info, "desc": info["desc"] or self.achievement.condition}
