from collections import defaultdict

from django.db.models import Count, Max
from django.urls import reverse

from community.notify import notify
from design.texts import lazy_text

from .models import BADGES, Achievement, CourseAchievements, UserBadge
from .rules import Results

TOPIC_POINTS = 2

# Yangi kursda tayyor turadigan to'plam. O'qituvchi har birini o'zgartirishi, o'chirishi yoki yutuqlardan butunlay voz kechishi mumkin
STANDARD = [
    ("first_step", Achievement.Rule.TOPICS_DONE, 1),
    ("perfect_score", Achievement.Rule.QUIZ_SCORE, 100),
    ("fast_coder", Achievement.Rule.EARLY, 1),
    ("bug_hunter", Achievement.Rule.BUG_HUNT, 0),
    ("graduate", Achievement.Rule.COURSE_DONE, 0),
]


# ------------------------------------------------------------------ Kursning yutuqlari
def enabled(course):
    return not CourseAchievements.objects.filter(course=course, enabled=False).exists()


def set_enabled(course, value):
    CourseAchievements.objects.update_or_create(course=course, defaults={"enabled": value})
    if value:
        check_course(course)


def missing_standard(course):
    have = set(course.achievements.values_list("code", flat=True))
    return [row for row in STANDARD if row[0] not in have]


def add_standard(course):
    """Tayyor to'plamning kursda yo'q yutuqlarini qo'shadi."""
    Achievement.objects.bulk_create(
        Achievement(course=course, code=code, icon=BADGES[code]["icon"], rule=rule, value=value) for code, rule, value in missing_standard(course))


def new_course(sender, instance, created, raw=False, **kwargs):
    """Kurs qayerdan yaratilgan bo'lmasin (sayt, /admin/), tayyor to'plam bilan boshlanadi."""
    if created and not raw:
        add_standard(instance)


START_STANDARD, START_OWN, START_OFF = "standard", "own", "off"


def start_course(course, choice):
    """Kurs yaratishdagi tanlov: tayyor to'plam, o'zi yaratadi yoki yutuqlarsiz."""
    if choice == START_OWN:
        course.achievements.all().delete()
    elif choice == START_OFF:
        set_enabled(course, False)


def copy_achievements(source, target, **maps):
    """Kurs nusxasiga yutuqlarni ko'chiradi. maps: quiz, assignment, topic — {eski id: yangi obyekt}."""
    target.achievements.all().delete()
    for old in source.achievements.all():
        fields = {f: getattr(old, f) for f in ("code", "icon", "title", "description", "rule", "value", "specific", "is_active")}
        linked = {name: found.get(getattr(old, f"{name}_id")) for name, found in maps.items()}
        Achievement.objects.create(course=target, **fields, **linked)
    if not enabled(source):
        set_enabled(target, False)


def course_view(course, student=None):
    """Kurs sahifasi uchun: berilayotgan yutuqlar va talaba olganlari, olinganlari oldinda. O'chirilgan bo'lsa — bo'sh."""
    if not enabled(course):
        return []
    earned = dict(UserBadge.objects.filter(course=course, user=student).values_list("achievement", "awarded_at")) if student else {}
    rows = [{"item": a, "info": a.info, "at": earned.get(a.pk)} for a in course.achievements.select_related("quiz", "assignment", "topic")
            if a.pk in earned or (a.is_active and not a.broken)]
    return sorted(rows, key=lambda r: r["at"] is None)


# ------------------------------------------------------------------ Berish
def award(user, achievement):
    _, created = UserBadge.objects.get_or_create(user=user, code=achievement.code, course_id=achievement.course_id,
                                                 defaults={"achievement": achievement})
    if created:
        notify(user, lazy_text("notice.yangi_yutuq", belgi=achievement.icon, yutuq=achievement.notice_title),
               reverse("accounts:profile_public", args=[user.username]))
    return created


def _check(course, student=None):
    if not enabled(course):
        return 0
    results, given = Results(course, student), 0
    has = defaultdict(set)
    for achievement_id, user_id in UserBadge.objects.filter(course=course, **({"user": student} if student else {})).values_list("achievement", "user"):
        has[achievement_id].add(user_id)
    for achievement in course.achievements.filter(is_active=True).select_related("quiz", "assignment", "topic"):
        if student and student.pk in has[achievement.pk]:
            continue
        new = results.winners(achievement) - has[achievement.pk]
        if new:
            users = [student] if student else [e.student for e in course.enrollments.filter(student__in=new).select_related("student")]
            given += sum(award(user, achievement) for user in users)
    return given


def check(student, course):
    """Talabaning natijasi o'zgardi: shartini bajargan yangi yutuqlari beriladi. Olingan yutuq hech qachon qaytarib olinmaydi."""
    return _check(course, student)


def check_course(course):
    """Yutuq qo'shildi yoki sharti o'zgardi: unga allaqachon erishgan talabalarga ham beriladi."""
    return _check(course)


def after_attempt(attempt):
    check(attempt.student, attempt.quiz.course)


def after_submission(submission):
    check(submission.student, submission.assignment.course)


def after_topic_complete(user, topic):
    check(user, topic.module.course)


def after_course_complete(enrollment):
    check(enrollment.student, enrollment.course)


# ------------------------------------------------------------------ Reyting
def leaderboard(course):
    """Kurs reytingi. Ball = testlar (kirish testidan tashqari, eng yaxshi natija) + baholangan topshiriq va ochiq savollar + mavzular (har biri 2 ball)."""
    from assessments.models import Attempt, OpenAnswer, Quiz, Submission
    from courses.models import Enrollment, TopicProgress

    points = defaultdict(float)
    for row in (
        Attempt.objects.filter(quiz__course=course).exclude(quiz__kind=Quiz.Kind.PRETEST)
        .values("student", "quiz").annotate(best=Max("score"))
    ):
        points[row["student"]] += row["best"]
    for row in OpenAnswer.objects.filter(question__course=course, status="graded").values("student", "question").annotate(best=Max("score")):
        points[row["student"]] += row["best"] or 0
    for row in (
        Submission.objects.filter(assignment__course=course, status=Submission.Status.GRADED)
        .values("student", "assignment").annotate(best=Max("total_score"))
    ):
        points[row["student"]] += row["best"] or 0
    for row in TopicProgress.objects.filter(topic__module__course=course).values("student").annotate(n=Count("id")):
        points[row["student"]] += row["n"] * TOPIC_POINTS
    badge_counts = {r["user"]: r["n"] for r in UserBadge.objects.filter(course=course).values("user").annotate(n=Count("id"))}

    rows = [
        {"student": e.student, "points": round(points.get(e.student_id, 0), 1), "badges": badge_counts.get(e.student_id, 0)}
        for e in Enrollment.objects.current().filter(course=course).select_related("student")
    ]
    rows.sort(key=lambda r: (-r["points"], r["student"].display_name.lower()))
    rank, prev = 0, None
    for i, row in enumerate(rows, start=1):
        if row["points"] != prev:
            rank, prev = i, row["points"]
        row["rank"] = rank
    return rows
