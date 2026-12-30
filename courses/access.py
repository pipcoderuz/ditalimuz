"""Kirish qoidalari: ixtiyoriy sanalar, kirish testi, progressiv o'qitish, mavzu elementlari, yakuniy bosqich va read-only.

Qoidalar qisqacha:
  * O'qituvchi/administrator uchun cheklov yo'q.
  * Qoralama va ochilish vaqti kelmagan mavzuni faqat kursni boshqaradiganlar ko'radi (courses/publishing.py).
  * Kurs va modul sanalari IXTIYORIY: sana berilmasa, cheklov ham yo'q. Berilgan bo'lsa — kurs boshlanmaguncha kontent yopiq,
    tugash sanasidan keyin kurs "faqat ko'rish" rejimiga o'tadi.
  * Kirish testi (pre-test) bo'lsa, u topshirilmaguncha modullar yopiq.
  * Progressiv o'qitish YOQILGAN bo'lsa:
      - mavzu: oldingi mavzu tugatilmaguncha yopiq; mavzuni tugatish uchun mavzuning MAJBURIY test/topshiriq/savollaridan o'tish kerak;
      - modul: oldingi modullar tugatilmaguncha yopiq (muddatidan oldin ham ochilishi mumkin);
      - yakuniy test/loyiha: barcha modullar tugagach ochiladi.
  * O'CHIRILGAN bo'lsa: modul (sanasi berilgan bo'lsa) o'z sanasida ochiladi, ichidagi hamma narsa erkin.
  * Kurs yakunlangan yoki tugash sanasi o'tgan bo'lsa — read-only: materiallar ochiq, topshirish bloklangan.
"""
from collections import defaultdict

from django.db.models import Exists, OuterRef, Prefetch, Q
from django.utils import timezone

from accounts.models import PlatformSettings
from assessments.models import Assignment, Attempt, OpenAnswer, OpenQuestion, Quiz, Submission
from design.texts import get_text

from .models import Course, Enrollment, Topic, TopicProgress


# ------------------------------------------------------------------ O'qituvchi qaysi talabalarni ko'radi (yagona qoida)
def visible_enrollments(user, include_closed=False):
    """Shu o'qituvchi ko'radigan talabalarning yozilishlari. Har qanday ro'yxat, hisob va baholash shundan o'tadi.

    * Administrator va kursning asosiy o'qituvchisi — hammasi.
    * Boshqa o'qituvchilar — guruhlar bo'linmagan bo'lsa hammasi, bo'lingan bo'lsa faqat o'z guruhlari.
    * Chat javobgari — chatiga javob beradigan talabalari (community/chat.py).
    Chiqarilgan va bloklanganlar faqat include_closed=True bo'lsa kiradi. Bahoni ko'rish huquqini Course.can_manage() tekshiradi."""
    from community.chat import answered_enrollments

    rows = Enrollment.objects.all() if include_closed else Enrollment.objects.current()
    if user.is_platform_admin:
        return rows
    if not user.is_teacher:
        return rows.none()
    return rows.filter(Q(course__in=Course.objects.generally_taught_by(user)) | Q(pk__in=Enrollment.objects.in_groups_of(user).values("pk"))
                       | Q(pk__in=answered_enrollments(user).values("pk")))


def only_visible(rows, user, course, student="student"):
    """Ishlar ro'yxatini (Submission, OpenAnswer...) ko'rinadigan talabalarniki bilan cheklaydi. course, student — maydon yo'llari."""
    return rows.filter(Exists(visible_enrollments(user).filter(course=OuterRef(course), student=OuterRef(student))))


def can_grade(user, course, student):
    """O'qituvchi shu talabaning ishini ko'rib, baholay oladimi (chiqarilgan talabaniki ham ko'rinadi)."""
    if course.can_own(user):
        return True
    return course.can_manage(user) and visible_enrollments(user, include_closed=True).filter(course=course, student=student).exists()


def teachers_of(course, student):
    """Talabaning ishi haqida xabar oladigan o'qituvchilar: guruhinikilar, bo'lmasa kursnikilar."""
    if course.groups_divided:
        row = Enrollment.objects.filter(course=course, student=student, group__isnull=False).select_related("group").first()
        if row and (own := row.group.active_teachers()):
            return own
    return course.general_teachers()


# ------------------------------------------------------------------ Sinov darsi
def trial_open(topic):
    """Mavzu hammaga, saytga kirmagan mehmonga ham ochiqmi: nashr qilingan, yopiq bo'lmagan kursning sinov darsi.

    Faqat dars materialini ochadi (matn, video, fayllar). Test, topshiriq va chat CourseState qoidalarida qoladi."""
    course = topic.module.course
    return course.is_public and course.trial_topic_id == topic.pk and topic.is_open


class Access:
    __slots__ = ("allowed", "reason")

    def __init__(self, allowed, reason=""):
        self.allowed, self.reason = allowed, reason

    def __bool__(self):
        return self.allowed


OK = Access(True)


class CourseState:
    def __init__(self, user, course):
        from assessments.sessions import close_expired

        self.user, self.course = user, course
        self.today = timezone.localdate()
        self.staff = user.can_teach
        self.manage = self.staff and course.can_manage(user)
        self.previewing = getattr(user, "previewing", False)       # «Talaba sifatida ko'rish»: qulflar ochiq (courses/preview.py)
        # membership — yozilish, chiqarilgan bo'lsa ham; enrollment — faqat kursga kira oladigan talabada
        self.membership = None if self.staff else Enrollment.objects.filter(course=course, student=user).select_related("group").first()
        self.enrollment = self.membership if self.membership and self.membership.is_open else None
        self.progressive = PlatformSettings.get().progressive_learning and not self.previewing
        # Qoralama va hali ochilmagan mavzular talabaning ro'yxatlariga umuman kirmaydi
        topics = Topic.objects.all() if self.manage else Topic.objects.live()
        self.modules = list(course.modules.prefetch_related(Prefetch("topics", topics), "topics__files"))
        self._module_by_id = {m.id: m for m in self.modules}
        self._topic_by_id = {t.id: t for m in self.modules for t in m.topics.all()}
        self.pretest = course.quizzes.filter(kind=Quiz.Kind.PRETEST).first()
        self.final_quiz = course.quizzes.filter(kind=Quiz.Kind.FINAL).first()
        self.final_assignment = course.assignments.filter(kind=Assignment.Kind.FINAL).first()

        self.done_topics, self.passed_quizzes, self.passed_assignments, self.passed_questions = set(), set(), set(), set()
        self.pretest_done = self.pretest is None
        if not self.staff:
            close_expired(student=user, quiz__course=course)        # vaqti tugab, yuborilmay qolgan test ham urinish
            self.done_topics = set(TopicProgress.objects.filter(student=user, topic__module__course=course).values_list("topic_id", flat=True))
            self.passed_quizzes = set(Attempt.objects.filter(student=user, quiz__course=course, passed=True).values_list("quiz_id", flat=True))
            self.passed_assignments = set(
                Submission.objects.filter(student=user, assignment__course=course, passed=True).values_list("assignment_id", flat=True)
            )
            self.passed_questions = set(
                OpenAnswer.objects.filter(student=user, question__course=course, passed=True).values_list("question_id", flat=True)
            )
            if self.pretest:
                self.pretest_done = Attempt.objects.filter(quiz=self.pretest, student=user).exists()

        # majburiy elementlar: modul darajasida va mavzu darajasida
        self._mod_quizzes, self._mod_assignments = defaultdict(list), defaultdict(list)
        self._top_quizzes, self._top_assignments, self._top_questions = defaultdict(list), defaultdict(list), defaultdict(list)
        for q in course.quizzes.filter(required=True):
            if q.kind == Quiz.Kind.MODULE:
                self._mod_quizzes[q.module_id].append(q.id)
            elif q.kind == Quiz.Kind.TOPIC:
                self._top_quizzes[q.topic_id].append(q.id)
        for a in course.assignments.filter(required=True):
            if a.kind == Assignment.Kind.MODULE:
                self._mod_assignments[a.module_id].append(a.id)
            elif a.kind == Assignment.Kind.TOPIC:
                self._top_assignments[a.topic_id].append(a.id)
        for oq in course.open_questions.filter(required=True):
            self._top_questions[oq.topic_id].append(oq.id)

    # ----- holat -----
    @property
    def enrolled(self):
        return self.enrollment is not None

    @property
    def read_only(self):
        if not self.enrollment:
            return False
        ended = self.course.end_date is not None and self.today > self.course.end_date
        return self.enrollment.status == Enrollment.Status.COMPLETED or ended

    @property
    def can_act(self):
        """Talaba test/topshiriq topshira oladimi (read-only emas)."""
        return self.enrolled and not self.read_only

    def topic_items_done(self, topic):
        """Mavzuning majburiy test/topshiriq/savollaridan o'tilganmi."""
        return (
            all(q in self.passed_quizzes for q in self._top_quizzes[topic.id])
            and all(a in self.passed_assignments for a in self._top_assignments[topic.id])
            and all(q in self.passed_questions for q in self._top_questions[topic.id])
        )

    def topics_done(self, module):
        return all(t.id in self.done_topics for t in module.topics.all())

    def module_passed(self, module):
        return (
            self.topics_done(module)
            and all(q in self.passed_quizzes for q in self._mod_quizzes[module.id])
            and all(a in self.passed_assignments for a in self._mod_assignments[module.id])
        )

    def all_modules_passed(self):
        return all(self.module_passed(m) for m in self.modules)

    # ----- kirish tekshiruvlari -----
    def _base(self):
        """None — to'siq yo'q; Access — natija aniq (ruxsat yoki rad)."""
        if self.staff or self.previewing:
            return OK
        if self.membership and not self.enrolled:
            return Access(False, get_text(f"closed.{self.membership.access}"))
        if not self.enrolled:
            return Access(False, get_text("closed.avval_kursga_yoziling"))
        if self.read_only:
            return OK
        if self.course.start_date and self.today < self.course.start_date:
            return Access(False, get_text("closed.kurs_sanasida_boshlanadi", sana=f"{self.course.start_date:%d.%m.%Y}"))
        return None

    def module_access(self, module):
        module = self._module_by_id.get(module.id, module)
        base = self._base()
        if base is not None:
            return base
        if not self.pretest_done:
            return Access(False, get_text("closed.avval_kirish_testini_pre_test"))
        if self.progressive:
            idx = self.modules.index(module)
            if not all(self.module_passed(m) for m in self.modules[:idx]):
                return Access(False, get_text("closed.oldingi_modulni_tugatib_otish_ballini"))
            return OK
        if module.start_date and self.today < module.start_date:
            return Access(False, get_text("closed.bu_modul_sanasida_ochiladi", sana=f"{module.start_date:%d.%m.%Y}"))
        return OK

    def topic_access(self, topic):
        if topic.id not in self._topic_by_id:
            return Access(False, get_text("closed.mavzu_hali_ochilmagan"))
        topic = self._topic_by_id[topic.id]
        module = self._module_by_id.get(topic.module_id, topic.module)
        acc = self.module_access(module)
        if not acc or self.staff or self.read_only or not self.progressive:
            return acc
        topics = list(module.topics.all())
        idx = next(i for i, t in enumerate(topics) if t.id == topic.id)
        if idx > 0 and topics[idx - 1].id not in self.done_topics:
            return Access(False, get_text("closed.avval_oldingi_mavzuni_tugating"))
        return OK

    def final_access(self):
        base = self._base()
        if base is not None:
            return base
        if not self.pretest_done:
            return Access(False, get_text("closed.avval_kirish_testini_pre_test"))
        if self.progressive and not self.all_modules_passed():
            return Access(False, get_text("closed.yakuniy_bosqich_barcha_modullarni_tugatgandan"))
        return OK

    def _module_level(self, module):
        module = self._module_by_id.get(module.id, module)
        acc = self.module_access(module)
        if not acc or self.staff or self.read_only or not self.progressive:
            return acc
        if not self.topics_done(module):
            return Access(False, get_text("closed.avval_modulning_barcha_mavzularini_tugating"))
        return OK

    def quiz_access(self, quiz):
        if quiz.kind == Quiz.Kind.PRETEST:
            base = self._base()
            return base if base is not None else OK
        if quiz.kind == Quiz.Kind.TOPIC:
            return self.topic_access(quiz.topic)
        if quiz.kind == Quiz.Kind.FINAL:
            return self.final_access()
        return self._module_level(quiz.module)

    def assignment_access(self, assignment):
        if assignment.kind == Assignment.Kind.FINAL:
            return self.final_access()
        if assignment.kind == Assignment.Kind.TOPIC:
            return self.topic_access(assignment.topic)
        return self._module_level(assignment.module)

    def open_question_access(self, question):
        return self.topic_access(question.topic)
