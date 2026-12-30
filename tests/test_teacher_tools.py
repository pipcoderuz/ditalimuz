"""O'qituvchi ishini tezlashtiradigan qulayliklar: tayyor izohlar, nashrdan oldingi tekshiruv, kursni talaba ko'zi bilan ko'rish."""
from unittest import mock

from django.urls import reverse

from accounts.models import User
from assessments.models import Assignment, Attempt, OpenQuestion, Quiz, QuizSession, SavedComment
from community.models import ChatRoom, Notification
from courses import readiness
from courses.models import Course, Enrollment, TopicProgress, Module, StudentGroup, Topic

from .helpers import BaseTest, enroll, full_course, mk_quiz, mk_user
from .test_desk import DeskBase


class SavedCommentTests(DeskBase):
    def save(self, text):
        return self.client.post(reverse("assessments:comment_save"), {"comment": text})

    def test_save_use_and_delete(self):
        self.login(self.teacher)
        resp = self.save("<p>Yaxshi <strong>ish</strong></p><script>alert(1)</script>")
        self.assertContains(resp, "data-saved-use")
        self.assertNotContains(resp, "<script")
        self.save("<p>Yaxshi <strong>ish</strong></p>")                      # aynan shunisi bor
        self.save("<p>Izoh yozing</p>")
        self.assertEqual(self.teacher.saved_comments.count(), 2)
        self.submit(self.s1)
        page = self.open(ish=self.key(self.assignment), talaba=self.s1.pk)
        self.assertContains(page, "data-saved-use", 2)
        first = self.teacher.saved_comments.first()
        self.assertNotContains(self.client.post(reverse("assessments:comment_delete", args=[first.pk])), "Yaxşi")
        self.assertEqual(self.teacher.saved_comments.count(), 1)

    def test_empty_and_limit(self):
        self.login(self.teacher)
        for blank in ("", "<p> </p>", "<p><br></p>"):
            self.assertEqual(self.save(blank).status_code, 400)
        SavedComment.objects.bulk_create(SavedComment(teacher=self.teacher, text=f"<p>{n}</p>") for n in range(SavedComment.LIMIT))
        resp = self.save("<p>yana</p>")
        self.assertEqual(resp.status_code, 400)
        self.assertIn(str(SavedComment.LIMIT), resp.json()["error"])
        self.assertEqual(SavedComment.objects.count(), SavedComment.LIMIT)

    def test_comments_are_personal(self):
        mine = SavedComment.objects.create(teacher=self.teacher, text="<p>Meniki</p>")
        other = mk_user("boshqa", "teacher")
        self.login(other)
        self.assertEqual(self.client.post(reverse("assessments:comment_delete", args=[mine.pk])).status_code, 404)
        self.assertNotContains(self.save("<p>Uniki</p>"), "Meniki")
        self.login(self.s1)
        self.assertNotEqual(self.save("<p>x</p>").status_code, 200)
        self.assertEqual(SavedComment.objects.count(), 2)
        self.login(self.teacher)
        self.assertEqual(self.client.get(reverse("assessments:comment_save")).status_code, 405)


class ReadinessTests(BaseTest):
    def setUp(self):
        self.teacher = mk_user("ustoz", "teacher")
        self.course = Course.objects.create(title="Yangi", slug="yangi-kurs", description="d", teacher=self.teacher)
        self.login(self.teacher)

    def labels(self):
        return [[r["label"] for r in g["rows"]] for g in readiness.gaps(self.course)]

    def publish(self, **extra):
        return self.client.post(reverse("courses:course_publish", args=[self.course.slug]), {"holat": "ochiq", **extra})

    def test_finds_what_is_missing(self):
        self.assertEqual(self.labels(), [["Yangi"]])
        m = Module.objects.create(course=self.course, title="M", order=1)
        self.assertEqual(self.labels(), [["M"]])
        t = Topic.objects.create(module=m, title="T", order=1)
        self.assertEqual(self.labels(), [["T"]])
        quiz = Quiz.objects.create(course=self.course, topic=t, kind="topic", title="Test")
        self.assertEqual(self.labels(), [["Test"]])                          # testi bor mavzu bo'sh emas
        a = Assignment.objects.create(course=self.course, topic=t, kind="topic", title="Uy ishi", description="x")
        self.assertEqual(self.labels(), [["Test"], ["Uy ishi"], ["Uy ishi"]])
        q = OpenQuestion.objects.create(course=self.course, topic=t, text="")
        self.assertEqual(self.labels()[-1], ["T"])
        page = self.client.get(reverse("courses:course_check", args=[self.course.slug]))
        self.assertContains(page, "Muddatsiz topşiriq")
        for group in page.context["gaps"]:
            for row in group["rows"]:
                self.assertEqual(self.client.get(row["url"]).status_code, 200, row)
        for x in (quiz, a, q):
            x.delete()
        Topic.objects.filter(pk=t.pk).update(content="<p>matn</p>")
        self.assertEqual(self.labels(), [])
        self.assertContains(self.client.get(reverse("courses:course_check", args=[self.course.slug])), "Kamçilik topilmadi")

    def test_ready_course_has_no_false_alarms(self):
        self.assertEqual(readiness.gaps(full_course(self.teacher, slug="tayyor").course), [])

    def test_publishing_with_gaps_shows_the_list_first(self):
        Course.objects.filter(pk=self.course.pk).update(is_published=False)
        back = reverse("courses:students", args=[self.course.slug])
        resp = self.publish(next=back)
        self.assertRedirects(resp, reverse("courses:course_check", args=[self.course.slug]) + "?next=" + back.replace("/", "%2F"))
        self.course.refresh_from_db()
        self.assertFalse(self.course.is_published)
        self.assertRedirects(self.publish(next=back, tasdiq="1"), back)
        self.course.refresh_from_db()
        self.assertTrue(self.course.is_published)

    def test_ready_course_is_published_at_once(self):
        course = full_course(self.teacher, slug="tayyor").course
        Course.objects.filter(pk=course.pk).update(is_published=False)
        self.client.post(reverse("courses:course_publish", args=[course.slug]), {"holat": "ochiq"})
        course.refresh_from_db()
        self.assertTrue(course.is_published)

    def test_edit_form_does_not_skip_the_list(self):
        Course.objects.filter(pk=self.course.pk).update(is_published=False)
        resp = self.client.post(reverse("courses:course_edit", args=[self.course.slug]), {"title": "Boshqa nom", "description": "d", "is_published": "on"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("courses:course_check", args=[self.course.slug]), resp.url)
        self.course.refresh_from_db()
        self.assertEqual((self.course.title, self.course.is_published), ("Boshqa nom", False))

    def test_other_teacher_cannot_open_it(self):
        self.login(mk_user("boshqa", "teacher"))
        self.assertIn(self.client.get(reverse("courses:course_check", args=[self.course.slug])).status_code, (302, 403, 404))
        self.publish(tasdiq="1")
        self.assertIn(self.client.post(reverse("courses:course_preview", args=[self.course.slug])).status_code, (302, 403, 404))
        self.assertNotIn("talaba_korinishi", self.client.session)


class PreviewTests(BaseTest):
    COUNTED = [User, Enrollment, Attempt, QuizSession, TopicProgress, Notification, ChatRoom]

    def setUp(self):
        self.teacher = mk_user("ustoz", "teacher")
        self.ctx = full_course(self.teacher)
        self.course = self.ctx.course
        self.quiz, _ = mk_quiz(self.course, None, "topic", topic=self.ctx.t3)
        self.login(self.teacher)
        self.before = self.counts()

    def counts(self):
        return [m.objects.count() for m in self.COUNTED]

    def start(self, course=None, **data):
        return self.client.post(reverse("courses:course_preview", args=[(course or self.course).slug]), data)

    def pages(self):
        c = self.course.slug
        return [reverse("courses:course_detail", args=[c]), self.ctx.t1.get_absolute_url(), self.ctx.t3.get_absolute_url(),
                self.quiz.get_absolute_url(), reverse("assessments:quiz_take", args=[self.quiz.pk]),
                self.ctx.a1.get_absolute_url(), self.ctx.final.get_absolute_url(), reverse("gamification:leaderboard", args=[c])]

    def test_student_pages_leave_no_trace(self):
        Course.objects.filter(pk=self.course.pk).update(is_published=False)
        self.start()
        for url in self.pages():
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            self.assertContains(resp, 'data-preview="1"', msg_prefix=url)
            self.assertNotContains(resp, "data-tabs", msg_prefix=url)
            self.assertNotContains(resp, reverse("courses:topic_edit", args=[self.ctx.t1.pk]), msg_prefix=url)
        self.assertEqual(self.counts(), self.before)
        self.course.refresh_from_db()
        self.assertFalse(self.course.is_published)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.teacher.pk)

    def test_learn_opens_a_lesson(self):
        self.start()
        resp = self.client.get(reverse("courses:learn", args=[self.course.slug]), follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-preview="1"')

    def test_nothing_can_be_sent(self):
        self.start()
        take = reverse("assessments:quiz_take", args=[self.quiz.pk])
        self.assertRedirects(self.client.post(take, {"start": "1"}), take)
        for url in (take, self.ctx.t1.get_absolute_url(), self.ctx.a1.get_absolute_url()):
            self.assertEqual(self.client.post(url, {"x": "1"}).status_code, 302, url)
        self.assertEqual(self.client.get(reverse("community:course_chat", args=[self.course.slug])).status_code, 302)
        self.assertEqual(self.counts(), self.before)

    def test_other_pages_stay_the_teachers(self):
        self.start()
        self.assertContains(self.client.get(reverse("courses:structure", args=[self.course.slug])), "data-tabs")
        other = full_course(self.teacher, slug="ikkinchi").course
        self.assertNotContains(self.client.get(other.get_absolute_url()), "data-preview=")

    def test_end_returns_to_the_same_page_as_teacher(self):
        url = self.ctx.t1.get_absolute_url()
        self.assertRedirects(self.start(next=url), url)
        self.assertRedirects(self.start(holat="tugat", next=url), url)
        self.assertNotContains(self.client.get(url), "data-preview=")

    def test_stops_when_the_course_is_taken_away(self):
        self.start()
        Course.objects.filter(pk=self.course.pk).update(teacher=mk_user("yangi", "teacher"))
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), "data-preview=")
        self.assertNotIn("talaba_korinishi", self.client.session)

    def test_session_key_gives_a_student_nothing(self):
        student = mk_user("s")
        self.login(student)
        session = self.client.session
        session["talaba_korinishi"] = self.course.pk
        session.save()
        Course.objects.filter(pk=self.course.pk).update(is_published=False)
        self.assertNotEqual(self.client.get(self.ctx.t1.get_absolute_url()).status_code, 200)
        self.client.logout()
        self.assertNotContains(self.client.get("/"), "data-preview=")

    def test_error_inside_a_page_keeps_nothing(self):
        self.start()
        with mock.patch("courses.views.render", side_effect=RuntimeError("xato")), self.assertRaises(RuntimeError):
            self.client.get(self.ctx.t1.get_absolute_url())
        self.assertEqual(self.counts(), self.before)

    def test_real_students_and_statistics_are_untouched(self):
        student = mk_user("s")
        enroll(self.course, student)
        StudentGroup.objects.create(course=self.course, name="1-guruh")
        self.start()
        for url in self.pages():
            self.client.get(url)
        resp = self.client.get(reverse("courses:students", args=[self.course.slug]))
        self.assertNotContains(resp, "korinish-")
        self.assertEqual(self.course.enrollments.count(), 1)
