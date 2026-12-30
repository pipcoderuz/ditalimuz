"""Savat, javob kaliti tuzatilganda qayta hisoblash, qoralama mavzu va bitta talabaga alohida imkoniyat."""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from assessments import practice
from assessments.models import Attempt, Extension, GradeChange, OpenQuestion, Quiz, Submission
from assessments.services import grade_submission
from community import chat
from community.models import ChatRoom, Notification
from courses import publishing, trash
from courses.access import CourseState
from courses.models import Certificate, Course, Enrollment, Module, Topic, TopicOpening, TopicProgress, TrashItem
from courses.points import course_points, topic_items
from courses.services import course_progress, try_complete
from telegram import schedule

from .helpers import BaseTest, answers, begin, enroll, full_course, mk_assignment, mk_quiz, mk_user, pass_pretest, send_answer, take


class Base(BaseTest):
    def setUp(self):
        cache.clear()
        self.teacher, self.s1, self.s2 = mk_user("ustoz", "teacher"), mk_user("ali"), mk_user("vali")
        self.ctx = full_course(self.teacher)
        self.course, self.topic = self.ctx.course, self.ctx.t1
        for s in (self.s1, self.s2):
            enroll(self.course, s)
            pass_pretest(self.ctx, s)
        self.quiz, self.items = mk_quiz(self.course, kind="topic", topic=self.topic, n=2, max_attempts=2)

    def take(self, student, flags, quiz=None, items=None):
        self.login(student)
        take(self.client, quiz or self.quiz, answers(items or self.items, flags))
        return Attempt.objects.filter(quiz=quiz or self.quiz, student=student).first()

    def post(self, name, *args, app="courses", **data):
        self.login(self.teacher)
        return self.client.post(reverse(f"{app}:{name}", args=args), data, follow=True)

    def page(self, user, url):
        self.login(user)
        return self.client.get(url)

    def notices(self, user):
        return list(Notification.objects.filter(user=user).values_list("text", flat=True))


class TrashTests(Base):
    def test_quiz_goes_to_trash_and_returns_with_results(self):
        at = self.take(self.s1, [True, True])
        before = course_points(self.course)
        page = self.page(self.teacher, reverse("assessments:quiz_delete", args=[self.quiz.pk]))
        self.assertContains(page, "1 ta test natijasi")
        self.assertTrue(Quiz.objects.filter(pk=self.quiz.pk).exists())          # GET hech narsani o'chirmaydi
        self.post("quiz_delete", self.quiz.pk, app="assessments")
        self.assertFalse(Quiz.objects.filter(pk=self.quiz.pk).exists())
        self.assertFalse(Attempt.objects.filter(pk=at.pk).exists())
        self.assertEqual((course_points(self.course), topic_items(self.course)), ({}, {}))
        for user, url in ((self.s1, self.quiz.get_absolute_url()), (self.s1, at.get_absolute_url()), (self.teacher, self.quiz.get_absolute_url())):
            self.assertEqual(self.page(user, url).status_code, 404, url)
        item = TrashItem.objects.get()
        self.assertContains(self.page(self.teacher, reverse("courses:trash", args=[self.course.slug])), "1 ta test natijasi")
        self.post("trash_restore", item.pk)
        self.assertEqual(course_points(self.course), before)
        self.assertEqual(self.page(self.s1, at.get_absolute_url()).status_code, 200)
        self.assertFalse(TrashItem.objects.exists())

    def test_topic_takes_its_items_and_earlier_deleted_ones_stay(self):
        a = mk_assignment(self.course, kind="topic", topic=self.topic)
        q = OpenQuestion.objects.create(course=self.course, topic=self.topic, text="<p>Savol?</p>")
        send_answer(a, self.s1, "javob")
        send_answer(q, self.s1, "javob")
        TopicProgress.objects.create(student=self.s1, topic=self.topic)
        first = trash.move(self.quiz, self.teacher)
        second = trash.move(self.topic, self.teacher)
        self.assertEqual((self.course.assignments.filter(pk=a.pk).count(), self.course.open_questions.count(), Submission.objects.count()), (0, 0, 0))
        self.assertEqual(course_progress(self.s1, self.course)[:2], (0, 2))
        self.assertIn(self.topic.title, trash.restore(first))                   # avval mavzuning o'zi qaytadi
        self.assertEqual(trash.restore(second), "")
        self.assertEqual((Submission.objects.count(), self.topic.quizzes.count(), course_progress(self.s1, self.course)[:2]), (1, 0, (1, 3)))
        self.assertEqual(trash.restore(first), "")
        self.assertEqual(self.topic.quizzes.get(), self.quiz)

    def test_module_and_every_page_opens_meanwhile(self):
        self.take(self.s1, [True, False])
        room = chat.item_room("quiz", self.quiz, self.s1)
        chat.send_message(room, self.s1, "savol")
        item = trash.move(self.ctx.m1, self.teacher)
        self.assertEqual((Module.objects.count(), Topic.objects.count(), ChatRoom.objects.filter(kind="item").count()), (1, 1, 0))
        slug = [self.course.slug]
        urls = [reverse(n, args=slug) for n in ("courses:course_detail", "courses:structure", "courses:trash", "assessments:desk_course", "analytics:course_analytics",
                                                "gamification:leaderboard", "gamification:achievements", "assessments:bank")]
        urls += [reverse("analytics:student_stats", args=[*slug, self.s1.pk]), reverse("analytics:overview"), reverse("analytics:behind")]
        for url in urls:
            self.assertEqual(self.page(self.teacher, url).status_code, 200, url)
        for url in (reverse("home"), self.course.get_absolute_url(), reverse("courses:learn", args=slug)):
            self.login(self.s1)
            self.assertEqual(self.client.get(url, follow=True).status_code, 200, url)
        trash.restore(item)
        self.assertEqual((Module.objects.count(), Topic.objects.count(), Attempt.objects.filter(quiz=self.quiz).count()), (2, 3, 1))

    def test_purge_after_thirty_days(self):
        at = self.take(self.s1, [True, True])
        old, fresh = trash.move(self.quiz, self.teacher), trash.move(self.ctx.quiz1, self.teacher)
        TrashItem.objects.filter(pk=old.pk).update(deleted_at=timezone.now() - timedelta(days=31))
        self.page(self.teacher, reverse("courses:trash", args=[self.course.slug]))
        self.assertFalse(Quiz.everything.filter(pk=self.quiz.pk).exists() or Attempt.everything.filter(pk=at.pk).exists())
        self.assertEqual(TrashItem.objects.get(), fresh)
        self.assertTrue(Quiz.everything.filter(pk=self.ctx.quiz1.pk).exists())

    def test_second_final_is_not_restored(self):
        item = trash.move(self.ctx.final, self.teacher)
        new = mk_assignment(self.course, None, "final")
        self.assertTrue(trash.restore(item))
        new.delete()
        self.assertEqual(trash.restore(item), "")

    def test_only_course_teachers(self):
        item = trash.move(self.quiz, self.teacher)
        self.login(mk_user("begona", "teacher"))
        self.assertEqual(self.client.get(reverse("courses:trash", args=[self.course.slug])).status_code, 403)
        self.assertEqual(self.client.post(reverse("courses:trash_restore", args=[item.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("assessments:quiz_delete", args=[self.ctx.quiz1.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("assessments:quiz_delete", args=[self.ctx.quiz1.pk])).status_code, 403)

    def test_running_quiz_waits_in_trash(self):
        self.login(self.s1)
        begin(self.client, self.quiz)
        self.quiz.sessions.update(ends_at=timezone.now() - timedelta(hours=1))
        item = trash.move(self.quiz, self.teacher)
        CourseState(self.s1, self.course)
        self.assertEqual(Attempt.everything.filter(quiz=self.quiz).count(), 0)
        trash.restore(item)
        CourseState(self.s1, self.course)
        self.assertEqual(Attempt.objects.filter(quiz=self.quiz).count(), 1)


class RegradeTests(Base):
    def fix_key(self, correct=1, text=None, **extra):
        """Birinchi savolda to'g'ri variantni almashtiradi (correct — nechanchi variant)."""
        q = self.items[0][0]
        choices = list(q.choices.all())
        data = {"text": text or q.text, "kind": "single", "points": q.points, "choices-TOTAL_FORMS": 2, "choices-INITIAL_FORMS": 2, "choices-MIN_NUM_FORMS": 0, "choices-MAX_NUM_FORMS": 1000}
        for i, c in enumerate(choices):
            data |= {f"choices-{i}-id": c.pk, f"choices-{i}-question": q.pk, f"choices-{i}-text": c.text}
        data[f"choices-{correct}-is_correct"] = "on"
        self.login(self.teacher)
        return self.client.post(reverse("assessments:question_edit", args=[q.pk]), data | extra)

    def url(self):
        return reverse("assessments:question_regrade", args=[self.items[0][0].pk])

    def test_asks_then_regrades_notifies_and_records(self):
        a1, a2 = self.take(self.s1, [False, True]), self.take(self.s2, [True, True])
        Notification.objects.all().delete()
        self.assertRedirects(self.fix_key(), self.url())
        self.assertEqual(Attempt.objects.get(pk=a1.pk).score, 50)               # tasdiqlanmaguncha o'zgarmaydi
        page = self.client.get(self.url())
        self.assertContains(page, "2 talabaning bali özgaradi")
        self.client.post(self.url())
        a1.refresh_from_db(), a2.refresh_from_db()
        self.assertEqual((a1.score, a1.passed, a2.score, a2.passed), (100, True, 50, False))
        self.assertEqual({g.student: (g.old, g.new, g.by, g.reason) for g in GradeChange.objects.all()},
                         {self.s1: (50, 100, self.teacher, "regrade"), self.s2: (100, 50, self.teacher, "regrade")})
        self.assertTrue(any("50" in t and "100" in t for t in self.notices(self.s1)))
        self.assertEqual(course_points(self.course)[self.s1.pk], 100)
        self.assertRedirects(self.client.get(self.url()), self.quiz.get_absolute_url())       # qayta so'ralmaydi

    def test_text_change_does_not_ask(self):
        self.take(self.s1, [False, True])
        self.assertRedirects(self.fix_key(correct=0, text="Yangi matn"), self.quiz.get_absolute_url())

    def test_declined_can_be_done_later(self):
        self.take(self.s1, [False, True])
        self.fix_key()
        self.assertContains(self.client.get(reverse("assessments:question_edit", args=[self.items[0][0].pk])), self.url())

    def test_best_attempt_unchanged(self):
        """Eng yaxshi bal o'zgarmasa, talabaga xabar bormaydi, lekin urinishdagi belgi yangilanadi."""
        first, second = self.take(self.s1, [False, True]), self.take(self.s1, [True, True])
        Notification.objects.all().delete()
        self.fix_key()
        self.assertContains(self.client.get(self.url()), "Heç kimning")
        self.client.post(self.url())
        self.assertEqual([Attempt.objects.get(pk=a.pk).score for a in (first, second)], [100, 50])
        self.assertEqual((self.notices(self.s1), GradeChange.objects.count()), ([], 0))

    def test_not_for_strangers(self):
        self.take(self.s1, [False, True])
        for user in (mk_user("begona", "teacher"), self.s1):
            self.login(user)
            self.assertIn(self.client.post(self.url()).status_code, (302, 403))
        self.assertEqual(Attempt.objects.get(quiz=self.quiz).score, 50)

    def test_manual_grades_are_recorded(self):
        a = mk_assignment(self.course, kind="topic", topic=self.topic)
        sub = send_answer(a, self.s1, "x")
        crit = list(a.criteria.all())
        for scores in ((40, 10, 10), (40, 30, 10), (40, 30, 10)):
            grade_submission(sub, self.teacher, [(c, s, None) for c, s in zip(crit, scores)], "")
        self.assertEqual(list(GradeChange.objects.order_by("id").values_list("old", "new")), [(None, 60), (60, 80)])
        page = self.page(self.teacher, reverse("courses:task_review", args=["assignment", a.pk, self.s1.pk]))
        self.assertContains(page, "Baho tarixi")
        self.assertContains(page, "60 → 80")


class DraftTests(Base):
    def test_quick_topic_is_a_silent_draft(self):
        self.post("topic_quick", self.ctx.m1.pk, title="Yangi mavzu")
        t = Topic.objects.get(title="Yangi mavzu")
        self.assertTrue(t.is_draft)
        self.assertEqual(self.notices(self.s1), [])
        self.assertNotContains(self.page(self.s1, self.course.get_absolute_url()), "Yangi mavzu")
        self.assertRedirects(self.page(self.s1, t.get_absolute_url()), self.course.get_absolute_url(), fetch_redirect_response=False)
        self.assertContains(self.page(self.teacher, self.course.get_absolute_url()), "Yangi mavzu")
        self.assertEqual(self.page(self.teacher, t.get_absolute_url()).status_code, 200)
        self.assertEqual(course_progress(self.s1, self.course)[1], 3)
        self.post("topic_publish", t.pk, holat="ochiq")
        self.post("topic_publish", t.pk, holat="ochiq")
        self.assertEqual(len(self.notices(self.s1)), 1)
        self.assertContains(self.page(self.s1, self.course.get_absolute_url()), "Yangi mavzu")

    def test_items_of_a_draft_are_closed_and_not_counted(self):
        t = Topic.objects.create(module=self.ctx.m1, title="Q", publish_at=None, announced=False)
        quiz, _ = mk_quiz(self.course, kind="topic", topic=t)
        a = mk_assignment(self.course, kind="topic", topic=t, due_days=1)
        self.assertNotIn(t.pk, topic_items(self.course))
        for url in (quiz.get_absolute_url(), a.get_absolute_url()):
            self.assertEqual(self.page(self.s1, url).status_code, 302)
        self.login(self.s1)
        self.client.post(reverse("assessments:answer_submit", args=["assignment", a.pk]), {"text": "x"})
        self.assertFalse(Submission.objects.exists())
        self.client.logout()
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), ">Q<")

    def test_form_schedules_and_opens_by_itself(self):
        at = timezone.localtime() + timedelta(days=1)
        url = reverse("courses:topic_create", args=[self.ctx.m1.pk])
        self.login(self.teacher)
        self.assertContains(self.client.post(url, {"title": "Ertaga", "opening": "vaqtida"}), "Oçiliş vaqtini kiriting")
        self.assertContains(self.client.post(url, {"title": "Ertaga", "opening": "vaqtida", "opens_at": "2020-01-01T10:00"}), "ötib ketgan")
        self.client.post(url, {"title": "Ertaga", "opening": "vaqtida", "opens_at": f"{at:%Y-%m-%dT%H:%M}"})
        t = Topic.objects.get(title="Ertaga")
        self.assertFalse(t.is_open or t.is_draft)
        noon = timezone.localtime().replace(hour=12)
        publishing.open_due(noon)
        self.assertEqual(self.notices(self.s1), [])
        Topic.objects.filter(pk=t.pk).update(publish_at=timezone.now() - timedelta(minutes=1))
        self.assertIn(t.pk, CourseState(self.s1, self.course)._topic_by_id)
        publishing.open_due(noon.replace(hour=3))                                # kechasi xabar yuborilmaydi
        self.assertEqual(self.notices(self.s1), [])
        publishing.open_due(noon)
        publishing.open_due(noon)
        self.assertEqual(len(self.notices(self.s1)), 1)

    def test_any_visit_sends_due_notices(self):
        Topic.objects.create(module=self.ctx.m1, title="Vaqti keldi", publish_at=timezone.now() - timedelta(minutes=1), announced=False)
        cache.clear()
        with mock.patch.object(publishing, "DAY_START", 0), mock.patch.object(publishing, "DAY_END", 24):
            self.page(self.s2, reverse("home"))
        self.assertEqual(len(self.notices(self.s1)), 1)

    def test_publish_all_ready_ones_with_one_notice(self):
        for title, content in (("A", "x"), ("B", "x"), ("Bo'sh", "")):
            Topic.objects.create(module=self.ctx.m1, title=title, content=content, publish_at=None, announced=False)
        later = Topic.objects.create(module=self.ctx.m1, title="K", content="x", publish_at=timezone.now() + timedelta(days=3), announced=False)
        self.post("topics_publish", self.course.slug)
        self.assertEqual(list(Topic.objects.waiting().order_by("pk").values_list("title", flat=True)), ["Bo'sh", "K"])
        self.assertFalse(Topic.objects.get(pk=later.pk).is_draft)
        self.assertEqual(len(self.notices(self.s1)), 1)

    def test_opened_topic_cannot_be_hidden(self):
        TopicOpening.objects.create(student=self.s1, topic=self.topic)
        self.post("topic_publish", self.topic.pk, holat="qoralama")
        self.post("topic_edit", self.topic.pk, title="T1", opening="qoralama")
        self.post("topic_publish", self.ctx.t3.pk, holat="qoralama")
        self.assertTrue(Topic.objects.get(pk=self.topic.pk).is_open)
        self.assertTrue(Topic.objects.get(pk=self.ctx.t3.pk).is_draft)

    def test_course_is_not_finished_while_topics_wait(self):
        trash.move(self.ctx.final, self.teacher)
        trash.move(self.ctx.quiz1, self.teacher)
        trash.move(self.ctx.a1, self.teacher)
        trash.move(self.quiz, self.teacher)
        for t in (self.ctx.t1, self.ctx.t2, self.ctx.t3):
            TopicProgress.objects.create(student=self.s1, topic=t)
        draft = Topic.objects.create(module=self.ctx.m2, title="Keyin", publish_at=None, announced=False)
        e = Enrollment.objects.get(student=self.s1)
        self.assertIsNone(try_complete(e))
        trash.move(draft, self.teacher)
        self.page(self.s1, reverse("courses:learn", args=[self.course.slug]))
        self.assertTrue(Certificate.objects.filter(enrollment=e).exists())

    def test_draft_trial_lesson_is_closed_to_guests(self):
        Course.objects.update(trial_topic=self.topic)
        self.client.logout()
        self.assertEqual(self.client.get(self.topic.get_absolute_url()).status_code, 200)
        Topic.objects.filter(pk=self.topic.pk).update(publish_at=None)
        self.assertEqual(self.client.get(self.topic.get_absolute_url()).status_code, 302)
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), self.topic.get_absolute_url())
        self.assertNotContains(self.client.get(reverse("sitemap")), self.topic.get_absolute_url())

    def test_copy_keeps_drafts(self):
        Topic.objects.filter(pk=self.topic.pk).update(publish_at=None, announced=False)
        trash.move(self.ctx.t2, self.teacher)
        Topic.objects.filter(pk=self.ctx.t3.pk).update(publish_at=timezone.now() + timedelta(days=2), announced=False)
        self.post("course_duplicate", self.course.slug)
        copy = Course.objects.exclude(pk=self.course.pk).get()
        self.assertEqual([(t.title, t.is_draft) for t in Topic.objects.filter(module__course=copy).order_by("title")], [("T1", True), ("T3", True)])


class ExtensionTests(Base):
    def extend(self, kind, item, student, **data):
        return self.post("task_extend", kind, item.pk, student.pk, **data)

    def test_deadline_for_one_student(self):
        a = mk_assignment(self.course, kind="topic", topic=self.topic, due_days=-1)
        sub = send_answer(a, self.s1, "x")
        self.assertTrue(sub.is_late)
        day = timezone.localdate() + timedelta(days=3)
        for bad in ("", "2026-02-31", "abc", f"{timezone.localdate() - timedelta(days=1)}", f"{day + timedelta(days=4000)}"):
            self.extend("assignment", a, self.s1, sana=bad)
        self.assertFalse(Extension.objects.exists())
        Notification.objects.all().delete()
        self.extend("assignment", a, self.s1, sana=f"{day}")
        self.assertEqual(timezone.localtime(a.due_at(self.s1)).date(), day)
        self.assertLess(a.due_at(self.s2), timezone.now())
        self.assertFalse(Submission.objects.get(pk=sub.pk).is_late)
        self.assertEqual(([t for t in self.notices(self.s1) if "uzaytirildi" in t][1:], self.notices(self.s2)), ([], []))
        self.assertTrue(any("uzaytirildi" in t for t in self.notices(self.s1)))
        self.assertTrue(send_answer(a, self.s2, "x").is_late)
        self.assertContains(self.page(self.s1, self.topic.get_absolute_url()), f"{day:%d.%m.%Y}")

    def test_reminder_follows_the_new_deadline(self):
        a = mk_assignment(self.course, kind="final", due_days=0)
        day = timezone.localdate() + timedelta(days=5)
        self.extend("assignment", a, self.s1, sana=f"{day}")
        noon = timezone.localtime().replace(hour=12, minute=0)
        self.assertNotIn(self.s1.pk, dict(schedule._approaching(a, noon)))
        self.assertIn(self.s2.pk, dict(schedule._approaching(a, noon)))
        self.assertIn(self.s1.pk, dict(schedule._approaching(a, noon + timedelta(days=5))))

    def test_not_after_course_end(self):
        a = mk_assignment(self.course, kind="final", due_days=0)
        Course.objects.update(end_date=timezone.localdate())
        self.extend("assignment", a, self.s1, sana=f"{timezone.localdate() + timedelta(days=2)}")
        self.assertFalse(Extension.objects.exists())

    def test_one_more_attempt(self):
        for _ in range(2):
            self.take(self.s1, [False, False])
        self.take(self.s1, [True, True])
        self.assertEqual(Attempt.objects.filter(quiz=self.quiz, student=self.s1).count(), 2)
        attempts = list(self.quiz.attempts.filter(student=self.s1))
        self.assertTrue(practice.answers_open(self.quiz, attempts))
        self.assertContains(self.page(self.teacher, reverse("courses:task_review", args=["quiz", self.quiz.pk, self.s1.pk])), "2/2")
        self.extend("quiz", self.quiz, self.s1)
        self.assertFalse(practice.answers_open(self.quiz, attempts))
        self.assertEqual((self.quiz.attempts_allowed(self.s1), self.quiz.attempts_allowed(self.s2)), (3, 2))
        self.take(self.s1, [True, True])
        self.assertEqual(Attempt.objects.filter(quiz=self.quiz, student=self.s1).count(), 3)

    def test_permissions_and_pretest(self):
        self.login(self.s1)
        url = reverse("courses:task_extend", args=["quiz", self.quiz.pk, self.s1.pk])
        self.assertIn(self.client.post(url).status_code, (302, 403))
        self.login(mk_user("begona", "teacher"))
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertEqual(self.extend("quiz", self.ctx.pre, self.s1).status_code, 404)
        self.assertFalse(Extension.objects.exists())

    def test_not_submitted_student_is_reachable_from_statistics(self):
        a = mk_assignment(self.course, kind="topic", topic=self.topic)
        page = self.page(self.teacher, reverse("analytics:student_stats", args=[self.course.slug, self.s1.pk]))
        link = f"{reverse('assessments:desk_course', args=[self.course.slug])}?ish=assignment-{a.pk}&talaba={self.s1.pk}"
        self.assertContains(page, link)
        self.assertContains(self.client.get(link), reverse("courses:task_extend", args=["assignment", a.pk, self.s1.pk]))
