"""Kurs yutuqlari: sozlash sahifasi, shartlar va berilishi."""
from importlib import import_module

from django.apps import apps
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from assessments.grading import grade_quiz
from assessments.models import OpenAnswer, OpenQuestion, Submission
from assessments.services import grade_open_answer, grade_submission
from community.models import Notification
from courses.duplicate import duplicate_course
from courses.models import Course, TopicProgress
from gamification import services
from gamification.models import Achievement, CourseAchievements, UserBadge

from .helpers import BaseTest, FakePost, answers, enroll, full_course, mk_assignment, mk_quiz, mk_user

STANDARD = {"first_step", "perfect_score", "fast_coder", "bug_hunter", "graduate"}
R = Achievement.Rule


class AchievementBase(BaseTest):
    def setUp(self):
        self.teacher, self.s1, self.s2 = mk_user("t1", "teacher"), mk_user("s1"), mk_user("s2")
        self.ctx = full_course(self.teacher)
        self.course = self.ctx.course
        enroll(self.course, self.s1), enroll(self.course, self.s2)
        self.url = reverse("gamification:achievements", args=[self.course.slug])
        self.new_url = reverse("gamification:achievement_create", args=[self.course.slug])
        self.login(self.teacher)

    def quiz_result(self, student, right, quiz=None):
        """right — 10 ta savoldan nechtasi to'g'ri."""
        if quiz is None:
            quiz = mk_quiz(self.course, self.ctx.m1, n=10)
        attempt = grade_quiz(quiz[0], student, FakePost(answers(quiz[1], [i < right for i in range(10)])), timezone.now())
        services.after_attempt(attempt)
        return quiz

    def make(self, **kw):
        return Achievement.objects.create(course=self.course, **{"title": "Yulduz", "rule": R.QUIZ_SCORE, "value": 90, **kw})

    def has(self, student, item):
        return UserBadge.objects.filter(user=student, achievement=item).exists()

    def post(self, url=None, **kw):
        return self.client.post(url or self.new_url, {"icon": "🚀", "title": "Yulduz", "rule": "quiz_score", "value": "80", "is_active": "on", **kw})


class RuleTests(AchievementBase):
    def test_quiz_score_threshold(self):
        item = self.make()
        self.quiz_result(self.s1, 9), self.quiz_result(self.s2, 8)
        self.assertTrue(self.has(self.s1, item))
        self.assertFalse(self.has(self.s2, item))

    def test_pretest_does_not_count(self):
        item = self.make(value=1)
        services.after_attempt(grade_quiz(self.ctx.pre, self.s1, FakePost(answers(self.ctx.pre_items, [True] * 4)), timezone.now()))
        self.assertFalse(self.has(self.s1, item))

    def test_only_chosen_quiz(self):
        chosen = mk_quiz(self.course, self.ctx.m1, n=10)
        item = self.make(quiz=chosen[0], specific=True)
        self.quiz_result(self.s1, 10)
        self.assertFalse(self.has(self.s1, item))
        self.quiz_result(self.s1, 10, chosen)
        self.assertTrue(self.has(self.s1, item))

    def test_deleted_target_never_becomes_any(self):
        chosen = mk_quiz(self.course, self.ctx.m1, n=10)
        item = self.make(quiz=chosen[0], specific=True)
        chosen[0].delete()
        self.quiz_result(self.s1, 10)
        self.assertFalse(self.has(self.s1, item))
        self.assertContains(self.client.get(self.url), "Tanlangan test, topşiriq")
        self.assertNotIn(item, [r["item"] for r in services.course_view(self.course, self.s1)])

    def test_assignment_grade(self):
        a = mk_assignment(self.course, self.ctx.m1)
        item = self.make(rule=R.WORK_SCORE, value=85)
        crit = list(a.criteria.all())
        for student, last in ((self.s1, 20), (self.s2, 10)):
            sub = Submission.objects.create(assignment=a, student=student)
            grade_submission(sub, self.teacher, [(crit[0], 40, ""), (crit[1], 30, ""), (crit[2], last, "")], "")
        self.assertTrue(self.has(self.s1, item))
        self.assertFalse(self.has(self.s2, item))

    def test_topic_average_counts_every_item(self):
        t = self.ctx.t1
        quiz = mk_quiz(self.course, None, "topic", n=10, topic=t)
        q = OpenQuestion.objects.create(course=self.course, topic=t, text="?", max_score=10, pass_score=6)
        item = self.make(rule=R.TOPIC_SCORE, value=80)
        self.quiz_result(self.s1, 10, quiz)
        self.assertFalse(self.has(self.s1, item))                    # savolga hali javob yo'q: o'rtacha 50
        grade_open_answer(OpenAnswer.objects.create(question=q, student=self.s1, text="x"), self.teacher, 7, "")
        self.assertTrue(self.has(self.s1, item))                     # (100 + 70) / 2

    def test_course_score(self):
        quiz = mk_quiz(self.course, None, "topic", n=10, topic=self.ctx.t1)
        high, low = self.make(rule=R.COURSE_SCORE, value=95), self.make(rule=R.COURSE_SCORE, value=60)
        self.quiz_result(self.s1, 7, quiz)
        self.assertFalse(self.has(self.s1, high))
        self.assertTrue(self.has(self.s1, low))

    def test_topics_done(self):
        item = self.make(rule=R.TOPICS_DONE, value=2)
        for topic, expected in ((self.ctx.t1, False), (self.ctx.t2, True)):
            TopicProgress.objects.create(student=self.s1, topic=topic)
            services.after_topic_complete(self.s1, topic)
            self.assertEqual(self.has(self.s1, item), expected)

    def test_early_days(self):
        a = mk_assignment(self.course, self.ctx.m1, due_days=5)
        five, six = self.make(rule=R.EARLY, value=5), self.make(rule=R.EARLY, value=6)
        services.after_submission(Submission.objects.create(assignment=a, student=self.s1))
        self.assertTrue(self.has(self.s1, five))
        self.assertFalse(self.has(self.s1, six))

    def test_not_enrolled_gets_nothing(self):
        item, guest = self.make(value=1), mk_user("s9")
        self.quiz_result(guest, 10)
        self.assertFalse(self.has(guest, item))

    def test_notified_once_and_kept_after_rule_change(self):
        item = self.make()
        self.quiz_result(self.s1, 10)
        self.quiz_result(self.s1, 10)
        self.assertEqual(Notification.objects.filter(user=self.s1, text__contains="Yulduz").count(), 1)
        self.post(reverse("gamification:achievement_edit", args=[item.pk]), rule="topics_done", value="50")
        self.assertTrue(self.has(self.s1, item))

    def test_every_rule_has_condition_and_works(self):
        for rule in R:
            item = self.make(rule=rule, value=5)
            self.assertNotIn("{", item.condition)
        services.check_course(self.course)
        a, q = mk_assignment(self.course, self.ctx.m1), mk_quiz(self.course, self.ctx.m1)[0]
        for rule, field in Achievement.TARGETS.items():
            item = self.make(rule=rule, value=5, specific=True, **{field: {"quiz": q, "assignment": a, "topic": self.ctx.t1}[field]})
            self.assertIn(item.target.title, item.condition)


class SettingsTests(AchievementBase):
    def test_new_course_has_standard_set(self):
        self.assertEqual(set(self.course.achievements.values_list("code", flat=True)), STANDARD)
        page = self.client.get(self.url)
        self.assertContains(page, "Birinçi qadam")
        self.assertNotContains(page, "Tayyor yutuqlarni qöşiş")

    def test_create_gives_to_those_who_already_did_it(self):
        self.quiz_result(self.s1, 8)
        self.assertRedirects(self.post(), self.url)
        item = Achievement.objects.get(title="Yulduz")
        self.assertEqual((item.icon, item.value, item.specific), ("🚀", 80, False))
        self.assertTrue(self.has(self.s1, item))
        self.assertFalse(self.has(self.s2, item))
        self.assertContains(self.client.get(self.url), "1 talaba olgan")

    def test_validation(self):
        for bad in ({"value": ""}, {"value": "0"}, {"value": "101"}, {"title": " "}, {"rule": "x"}, {"icon": "<b>"}, {"rule": "early", "value": "900"},
                    {"quiz": str(self.ctx.pre.pk)}):
            self.assertEqual(self.post(**bad).status_code, 200, bad)
        self.assertFalse(Achievement.objects.filter(title="Yulduz").exists())
        self.assertEqual(self.post(rule="course_done", value="").status_code, 302)

    def test_target_of_other_rule_is_dropped(self):
        self.post(rule="topics_done", value="3", quiz=str(self.ctx.quiz1.pk))
        item = Achievement.objects.get(title="Yulduz")
        self.assertIsNone(item.quiz)
        self.assertFalse(item.specific)
        self.post(title="Bitta", quiz=str(self.ctx.quiz1.pk))
        self.assertTrue(Achievement.objects.get(title="Bitta").specific)

    def test_other_courses_quiz_refused(self):
        other = full_course(mk_user("t2", "teacher"), slug="boshqa")
        self.assertEqual(self.post(quiz=str(other.quiz1.pk)).status_code, 200)

    def test_untouched_standard_stays_translated(self):
        item = self.course.achievements.get(code="graduate")
        page = self.client.get(reverse("gamification:achievement_edit", args=[item.pk]))
        first = page.context["form"].initial
        self.post(reverse("gamification:achievement_edit", args=[item.pk]), icon="👑", title=first["title"], description=first["description"], rule="course_done", value="")
        item.refresh_from_db()
        self.assertEqual((item.icon, item.title, item.description), ("👑", "", ""))
        with override("ru"):
            self.assertEqual(item.info["title"], "Выпускник курса")

    def test_paused_is_not_given(self):
        self.post(is_active="")
        self.quiz_result(self.s1, 10)
        self.assertFalse(self.has(self.s1, Achievement.objects.get(title="Yulduz")))

    def test_delete_and_restore_standard(self):
        item = self.course.achievements.get(code="perfect_score")
        self.quiz_result(self.s1, 10)
        self.assertTrue(self.has(self.s1, item))
        self.client.post(reverse("gamification:achievement_delete", args=[item.pk]))
        self.assertFalse(UserBadge.objects.filter(user=self.s1, code="perfect_score").exists())
        self.client.post(reverse("gamification:achievements_standard", args=[self.course.slug]))
        self.assertTrue(UserBadge.objects.filter(user=self.s1, code="perfect_score").exists())
        self.assertEqual(set(self.course.achievements.values_list("code", flat=True)), STANDARD)

    def test_course_without_achievements(self):
        item = self.make()
        self.quiz_result(self.s1, 10)
        switch = reverse("gamification:achievements_switch", args=[self.course.slug])
        self.client.post(switch, {"holat": "ochirilgan"})
        self.quiz_result(self.s2, 10)
        self.assertFalse(self.has(self.s2, item))
        self.login(self.s1)
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), "Yulduz")
        self.assertNotContains(self.client.get(reverse("gamification:leaderboard", args=[self.course.slug])), "Yutuqlar")
        self.assertContains(self.client.get(reverse("accounts:profile_public", args=["s1"])), "Yulduz")      # olingani profilda qoladi
        self.login(self.teacher)
        self.client.post(switch, {"holat": "yoqilgan"})
        self.assertTrue(self.has(self.s2, item))

    def test_only_course_manager(self):
        item = self.make()
        pages = [self.url, self.new_url, reverse("gamification:achievement_edit", args=[item.pk])]
        actions = [reverse("gamification:achievement_delete", args=[item.pk]), reverse("gamification:achievements_switch", args=[self.course.slug]),
                   reverse("gamification:achievements_standard", args=[self.course.slug])]
        for user in (mk_user("t2", "teacher"), self.s1):
            self.login(user)
            for url in pages + actions:
                self.assertEqual(self.client.post(url, {}).status_code, 403, url)
        self.login(self.teacher)
        self.assertEqual(self.client.get(actions[0]).status_code, 405)

    def test_student_sees_earned_first(self):
        item = self.make()
        self.quiz_result(self.s1, 9)
        rows = services.course_view(self.course, self.s1)
        self.assertEqual([r["item"] for r in rows if r["at"]], [item])
        self.assertEqual(rows[0]["item"], item)
        self.login(self.s1)
        self.assertContains(self.client.get(self.course.get_absolute_url()), "Olingan:")

    def test_title_is_escaped(self):
        self.make(title="<b>x</b>")
        self.assertNotContains(self.client.get(self.url), "<b>x</b>")


class StartAndCopyTests(AchievementBase):
    def create(self, **kw):
        self.client.post(reverse("courses:course_create"), {"title": "Yangi", "description": "d", **kw})
        return Course.objects.get(title="Yangi")

    def test_choice_on_course_creation(self):
        self.assertContains(self.client.get(reverse("courses:course_create")), 'name="achievements"', count=3)
        for choice, codes, on in (("", STANDARD, True), ("standard", STANDARD, True), ("own", set(), True), ("off", STANDARD, False)):
            course = self.create(achievements=choice)
            self.assertEqual((set(course.achievements.values_list("code", flat=True)), services.enabled(course)), (codes, on), choice)
            course.delete()
        self.assertNotContains(self.client.get(reverse("courses:course_edit", args=[self.course.slug])), 'name="achievements"')

    def test_duplicate_points_to_own_items(self):
        self.course.achievements.filter(code="bug_hunter").delete()
        self.make(title="Nishon", quiz=self.ctx.quiz1, specific=True)
        services.set_enabled(self.course, False)
        copy = duplicate_course(self.course, "nusxa")
        self.assertEqual(copy.achievements.count(), 5)
        self.assertEqual(copy.achievements.get(title="Nishon").quiz.course, copy)
        self.assertFalse(services.enabled(copy))
        self.assertEqual(self.course.achievements.count(), 5)

    def test_migration_links_old_badges(self):
        Achievement.objects.all().delete()
        old = UserBadge.objects.create(user=self.s1, code="graduate", course=self.course)
        import_module("gamification.migrations.0003_standard_achievements").forwards(apps, None)
        old.refresh_from_db()
        self.assertEqual(old.achievement.code, "graduate")
        self.assertEqual({(a.code, a.icon, a.rule, a.value) for a in self.course.achievements.all()},
                         {(code, a["icon"], rule, value) for code, rule, value in services.STANDARD for a in [services.BADGES[code]]})
        self.assertFalse(CourseAchievements.objects.exists())
