"""Yutuq shartlari: kursdagi natijalarga qarab kim qaysi yutuqqa loyiqligini aniqlaydi.

Shart har doim bazadagi holatdan hisoblanadi, bitta voqeadan emas. Shu sabab yutuq keyin qo'shilsa yoki sharti o'zgarsa,
unga avvalroq erishgan talabalar ham topiladi. Ballar courses/points.py dan olinadi (100 balldan). Kirish testi hisobga kirmaydi.
"""
from datetime import timedelta
from functools import cached_property

from django.db.models import Count, Q
from django.utils import timezone

BUG_HUNT_MIN_QUESTIONS = 2          # kamida shuncha «xatoni top» savoli bo'lishi kerak
BUG_HUNT_DEFAULT_LIMIT_SECONDS = 600  # vaqt chegarasi berilmagan testda "tez" = 10 daqiqa ichida


class Results:
    """Kurs natijalari: student berilsa faqat o'sha talabaniki, bo'lmasa hammaniki. Har jadval bir marta o'qiladi."""

    def __init__(self, course, student=None):
        self.course, self.student = course, student
        self.who = {"student": student} if student else {}

    @cached_property
    def students(self):
        return set(self.course.enrollments.current().filter(**self.who).values_list("student_id", flat=True))

    @cached_property
    def attempts(self):
        from assessments.models import Attempt, Quiz

        return Attempt.objects.filter(quiz__course=self.course, **self.who).exclude(quiz__kind=Quiz.Kind.PRETEST).order_by()

    @cached_property
    def scores(self):
        """[(talaba, "quiz" yoki "assignment", element id, 100 balldan eng yaxshi baho)]"""
        from courses.points import item_scores

        return [(student, *key.split("-"), got) for student, items in item_scores(self.course, self.student).items() for key, got in items.items()]

    @cached_property
    def topics_done(self):
        from courses.models import TopicProgress

        rows = TopicProgress.objects.filter(topic__module__course=self.course, **self.who).order_by()
        return list(rows.values_list("student").annotate(Count("id")))

    @cached_property
    def early_days(self):
        """[(talaba, topshiriq, muddatdan necha kun oldin)] — muddatli topshiriqlarning har bir ishi bo'yicha."""
        from assessments.models import Submission, extended_dues

        out, extended = [], extended_dues(assignment__course=self.course, **self.who)
        for sub in Submission.objects.filter(assignment__course=self.course, **self.who).select_related("student", "assignment__course"):
            due = sub.assignment.due_at(sub.student, extended)
            if due:
                left = timezone.localtime(due).date() - timezone.localtime(sub.submitted_at).date()
                out.append((sub.student_id, sub.assignment_id, left / timedelta(days=1)))
        return out

    # ----- shartlar: har biri loyiq talabalar id to'plamini qaytaradi -----
    @staticmethod
    def _reached(rows, need, target_id):
        return {student for student, item, got in rows if got >= need and (target_id is None or item == target_id)}

    def quiz_score(self, need, target_id):
        return self._reached([(s, int(pk), got) for s, kind, pk, got in self.scores if kind == "quiz"], need, target_id)

    def work_score(self, need, target_id):
        return self._reached([(s, int(pk), got) for s, kind, pk, got in self.scores if kind == "assignment"], need, target_id)

    def topic_score(self, need, target_id):
        from courses.points import topic_points

        rows = [(student, topic, got) for student, topics in topic_points(self.course, self.student).items() for topic, got in topics.items()]
        return self._reached(rows, need, target_id)

    def course_score(self, need, target_id):
        from courses.points import course_points

        return {student for student, got in course_points(self.course, self.student).items() if got >= need}

    def early(self, need, target_id):
        return self._reached(self.early_days, need, target_id)

    def topics_done_rule(self, need, target_id):
        return {student for student, n in self.topics_done if n >= need}

    def course_done(self, need, target_id):
        from courses.models import Enrollment

        return set(self.course.enrollments.filter(status=Enrollment.Status.COMPLETED, **self.who).values_list("student_id", flat=True))

    def bug_hunt(self, need, target_id):
        bug = Q(answers__question__is_bug_hunt=True)
        rows = self.attempts.annotate(bugs=Count("answers", filter=bug), right=Count("answers", filter=bug & Q(answers__is_correct=True))) \
            .filter(bugs__gte=BUG_HUNT_MIN_QUESTIONS).values_list("student", "bugs", "right", "duration_seconds", "quiz__time_limit_minutes")
        return {student for student, bugs, right, seconds, limit in rows
                if bugs == right and seconds <= (limit * 60 / 2 if limit else BUG_HUNT_DEFAULT_LIMIT_SECONDS)}

    def winners(self, achievement):
        """Shu yutuq shartini bajargan, kursga yozilgan talabalar."""
        if achievement.broken:
            return set()
        check = getattr(self, "topics_done_rule" if achievement.rule == "topics_done" else achievement.rule)
        target = achievement.target
        return check(achievement.value, target.pk if target else None) & self.students
