"""Kursda o'qish tartibi: yon menyuli kirish, chatdan topshirish, kurs chati, mavzu fayllari, nisbiy muddat va 100 ballik kurs bali."""
from datetime import datetime, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlatformSettings
from assessments.codeutils import submission_sources
from assessments.grading import grade_quiz
from assessments.models import Assignment, OpenAnswer, OpenQuestion, PlagiarismFlag, Submission, add_period
from community import chat
from community.models import ChatAttachment, ChatMessage, ChatRoom, Notification
from courses.models import Course, Module, Topic, TopicFile, TopicOpening, TopicProgress
from courses.points import course_points, item_scores, topic_points

from .helpers import BaseTest, FakePost, answers, enroll, full_course, mk_assignment, mk_quiz, mk_user, pass_pretest, zip_upload

CODE = "def yigindi(sonlar):\n    jami = 0\n    for son in sonlar:\n        jami += son\n    return jami\n\nprint(yigindi([1, 2, 3]))"


def upload(name, data=b"x", kind="application/octet-stream"):
    return SimpleUploadedFile(name, data, content_type=kind)


class FlowBase(BaseTest):
    def setUp(self):
        self.teacher, self.other, self.admin = mk_user("t1", "teacher"), mk_user("t2", "teacher"), mk_user("boss", "admin")
        self.s1, self.s2 = mk_user("s1"), mk_user("s2")
        self.ctx = full_course(self.teacher)
        self.course, self.topic = self.ctx.course, self.ctx.t1
        for s in (self.s1, self.s2):
            enroll(self.course, s)
            pass_pretest(self.ctx, s)
        self.assignment = mk_assignment(self.course, kind="topic", topic=self.topic)
        self.question = OpenQuestion.objects.create(course=self.course, topic=self.topic, text="Sikl nima?", max_score=10, pass_score=6)

    def send(self, kind, body="", student=None, files=(), **data):
        student = student or self.s1
        self.login(student)
        room = chat.item_room(kind, self.assignment if kind == "assignment" else self.question, student)
        return self.client.post(reverse("community:chat_send", args=[room.pk]), {"body": body, "files": list(files), **data})

    def item(self, kind="assignment"):
        self.login(self.s1)
        return next(i for i in self.client.get(self.topic.get_absolute_url()).context["items"] if i["kind"] == kind)

    def star(self, kind, item, stars, student=None):
        args = [kind, item.pk, (student or self.s1).pk]
        self.login(self.teacher)
        version = self.client.get(reverse("courses:task_review", args=args)).context["version"]
        return self.client.post(reverse("courses:task_grade", args=args), {"stars": stars, "work": version})


class EnterCourseTests(FlowBase):
    def learn(self):
        return self.client.get(reverse("courses:learn", args=[self.course.slug]))

    def test_course_card_and_learn_lead_to_current_lesson(self):
        self.login(self.s1)
        self.assertContains(self.client.get(reverse("courses:course_list")), reverse("courses:learn", args=[self.course.slug]))
        self.assertRedirects(self.learn(), self.topic.get_absolute_url())
        self.assertContains(self.client.get(self.topic.get_absolute_url()), 'id="course-nav"')
        TopicProgress.objects.create(student=self.s1, topic=self.topic)
        self.assertRedirects(self.learn(), self.ctx.t2.get_absolute_url())
        TopicProgress.objects.create(student=self.s1, topic=self.ctx.t2)
        self.assertRedirects(self.learn(), self.ctx.quiz1.get_absolute_url())                 # modul testi

    def test_course_page_has_menu(self):
        for user in (self.s1, self.teacher, self.admin, self.other):
            self.login(user)
            self.assertContains(self.client.get(self.course.get_absolute_url()), 'id="course-nav"')

    def test_new_student_goes_to_pretest(self):
        s3 = mk_user("s3")
        self.login(s3)
        resp = self.client.post(reverse("courses:enroll", args=[self.course.slug]), follow=True)
        self.assertEqual(resp.redirect_chain[-1][0], self.ctx.pre.get_absolute_url())

    def test_outsiders(self):
        self.login(mk_user("s3"))
        self.assertRedirects(self.learn(), self.course.get_absolute_url())
        self.login(self.teacher)
        self.assertRedirects(self.learn(), self.course.get_absolute_url())
        Course.objects.update(is_published=False)
        self.login(self.s1)
        self.assertEqual(self.learn().status_code, 403)

    def test_finished_course_opens_last_topic(self):
        self.course.enrollments.filter(student=self.s1).update(status="completed")
        self.login(self.s1)
        self.assertRedirects(self.learn(), self.ctx.t3.get_absolute_url())


class SubmitByChatTests(FlowBase):
    def test_no_start_button_for_assignment(self):
        self.login(self.s1)
        self.assertNotContains(self.client.get(self.topic.get_absolute_url()), self.assignment.get_absolute_url())

    def test_file_code_and_zip_become_one_submission(self):
        resp = self.send("assignment", files=[upload("main.py", b"print(1)"), zip_upload({"p/util.py": "x = 1"}, "ish.zip")])
        self.assertEqual((resp.status_code, resp.json()["message"]["recorded"]), (200, True))
        self.send("assignment", CODE, code="1")
        self.send("assignment", "Ustoz, tekshirib bering")
        sub = Submission.objects.get()
        self.assertEqual((sub.method, sub.status, sub.chat_messages.count(), sub.is_late), ("chat", "submitted", 2, False))
        self.assertEqual(dict(submission_sources(sub)), {"main.py": "print(1)", "ish/p/util.py": "x = 1", "chat-1.txt": CODE})
        self.assertEqual(Notification.objects.filter(user=self.teacher, url__endswith=f"?ish=assignment-{self.assignment.pk}&talaba={self.s1.pk}").count(), 1)
        self.assertEqual(self.item()["status"], "pending")
        self.login(self.teacher)
        self.assertContains(self.client.get(sub.get_absolute_url()), "main.py")

    def test_plain_talk_is_not_work_but_can_be_graded(self):
        self.send("assignment", "Shartini tushunmadim")
        self.assertEqual((Submission.objects.count(), self.item()["status"]), (0, "new"))
        self.assertEqual(self.star("assignment", self.assignment, 4).status_code, 200)
        sub = Submission.objects.get()
        self.assertEqual((sub.total_score, sub.passed, sub.method), (80, True, "chat"))
        self.assertIn("Shartini tushunmadim", sub.comment)

    def test_github_link_is_work(self):
        self.send("assignment", "Mana: https://github.com/ali/loyiha.")
        self.assertEqual(Submission.objects.get().github_url, "https://github.com/ali/loyiha")

    def test_after_fail_new_file_opens_new_work_and_after_pass_nothing(self):
        self.send("assignment", files=[upload("a.py")])
        self.star("assignment", self.assignment, 1)
        self.send("assignment", "Nega bir yulduz?")
        self.assertEqual((Submission.objects.count(), self.item()["status"]), (1, "failed"))
        self.send("assignment", files=[upload("b.py")])
        self.assertEqual((Submission.objects.count(), self.item()["status"]), (2, "pending"))
        self.star("assignment", self.assignment, 5)
        self.send("assignment", files=[upload("c.py")])
        self.assertEqual((Submission.objects.count(), self.item()["status"]), (2, "passed"))

    def test_teacher_cannot_grade_unseen_file(self):
        self.send("assignment", files=[upload("a.py")])
        args = ["assignment", self.assignment.pk, self.s1.pk]
        self.login(self.teacher)
        version = self.client.get(reverse("courses:task_review", args=args)).context["version"]
        self.send("assignment", files=[upload("b.py")])
        self.login(self.teacher)
        self.assertEqual(self.client.post(reverse("courses:task_grade", args=args), {"stars": 5, "work": version}).status_code, 409)

    def test_question_answer_by_chat(self):
        self.send("question", "Takrorlash <b>")
        self.send("question", "for i in x:\n    pass", code="1")
        a = OpenAnswer.objects.get()
        self.assertEqual(a.status, "submitted")
        self.assertIn("Takrorlash &lt;b&gt;", a.text)
        self.assertIn("<pre>", a.text)
        self.star("question", self.question, 2)
        self.send("question", "Nega kam?")
        a.refresh_from_db()
        self.assertEqual((a.score, a.status), (4, "graded"))
        self.send("question", files=[upload("javob.txt")])
        a.refresh_from_db()
        self.assertEqual((a.score, a.status), (None, "submitted"))
        self.star("question", self.question, 5)
        a.refresh_from_db()
        self.assertTrue(a.passed)

    def test_same_code_from_two_students_is_flagged(self):
        Assignment.objects.update(check_plagiarism=True)
        for s in (self.s1, self.s2):
            self.send("assignment", CODE + "\nprint(yigindi([4, 5, 6]))", student=s, code="1")
        self.assertEqual(PlagiarismFlag.objects.get().score, 100)

    def test_short_equal_code_is_not_flagged(self):
        Assignment.objects.update(check_plagiarism=True)
        for s in (self.s1, self.s2):
            self.send("assignment", student=s, files=[upload("a.py", b"print(1)")])
        self.assertEqual(PlagiarismFlag.objects.count(), 0)

    def test_locked_topic_and_finished_course_record_nothing(self):
        self.course.enrollments.filter(student=self.s1).update(status="completed")
        self.assertEqual(self.send("assignment", files=[upload("a.py")]).status_code, 200)
        self.assertEqual(Submission.objects.count(), 0)
        locked = mk_assignment(self.course, kind="topic", topic=self.ctx.t2)
        chat.send_message(chat.item_room("assignment", locked, self.s2), self.s2, "x = 1", is_code=True)
        self.assertEqual(Submission.objects.count(), 0)

    def test_chat_switched_off_keeps_old_form(self):
        PlatformSettings.get()
        PlatformSettings.objects.update(chat_enabled=False)
        self.login(self.s1)
        self.assertContains(self.client.get(self.topic.get_absolute_url()), self.assignment.get_absolute_url())
        page = self.client.get(self.assignment.get_absolute_url())
        self.assertEqual([v for v, _ in page.context["form"].fields["method"].choices], ["zip", "github"])


class AttachmentTests(FlowBase):
    def test_access_and_safe_download(self):
        self.send("assignment", files=[upload("evil.html", b"<script>1</script>", "text/html"), upload("rasm.png", b"<script>", "image/png")])
        page, image = ChatAttachment.objects.order_by("id")
        self.assertNotIn(".html", page.file.name)
        self.course.chat_responders.set([self.other])
        for user, code in ((self.s1, 200), (self.teacher, 200), (self.other, 200), (self.admin, 200), (self.s2, 403)):
            self.login(user)
            self.assertEqual(self.client.get(page.get_absolute_url()).status_code, code, user.username)
        self.login(self.s1)
        resp = self.client.get(page.get_absolute_url())
        self.assertEqual((resp["Content-Type"], resp["Content-Disposition"]), ("application/octet-stream", 'attachment; filename="evil.html"'))
        resp = self.client.get(image.get_absolute_url())
        self.assertEqual((resp["Content-Type"], resp["X-Content-Type-Options"]), ("image/png", "nosniff"))

    def test_limits(self):
        with self.settings(MAX_ZIP_MB=0):
            self.assertEqual(self.send("assignment", files=[upload("a.py")]).status_code, 400)
        self.assertEqual(self.send("assignment", files=[upload(f"{i}.py") for i in range(chat.MAX_FILES + 1)]).status_code, 400)
        self.assertEqual(self.send("assignment", "x" * 3000).status_code, 400)
        self.assertEqual(self.send("assignment", "x" * 3000, code="1").status_code, 200)
        self.assertEqual(ChatMessage.objects.count(), 1)


class CourseChatTests(FlowBase):
    def test_one_room_for_all_topics(self):
        TopicProgress.objects.create(student=self.s1, topic=self.topic)
        self.login(self.s1)
        rooms = {self.client.get(t.get_absolute_url()).context["chat_room"].pk for t in (self.topic, self.ctx.t2)}
        self.assertEqual(len(rooms), 1)
        self.assertRedirects(self.client.get(reverse("community:course_chat", args=[self.course.slug])), reverse("community:chat_room", args=[*rooms]))
        self.assertContains(self.client.get(reverse("community:chat_room", args=[*rooms])), self.course.title)

    def test_message_remembers_lesson(self):
        room = chat.course_room(self.course, self.s1)
        self.login(self.s1)
        url = reverse("community:chat_send", args=[room.pk])
        self.assertEqual(self.client.post(url, {"body": "?", "topic": self.ctx.t2.pk}).json()["message"]["topic"]["title"], "T2")
        foreign = Topic.objects.create(module=Module.objects.create(course=Course.objects.create(title="B", slug="b"), title="M"), title="Begona")
        self.assertIsNone(self.client.post(url, {"body": "?", "topic": foreign.pk}).json()["message"]["topic"])

    def test_not_enrolled(self):
        self.login(mk_user("s3"))
        self.assertEqual(self.client.get(reverse("community:course_chat", args=[self.course.slug])).status_code, 404)


class TopicFilesTests(FlowBase):
    def test_add_and_remove_many(self):
        self.login(self.teacher)
        url = reverse("courses:topic_edit", args=[self.topic.pk])
        base = {"title": "T1", "content": "x"}
        self.client.post(url, {**base, "files": [upload("a.pdf"), upload("b.docx"), upload("c.zip")]})
        self.assertEqual([(f.name, f.size) for f in self.topic.files.all()], [("a.pdf", 1), ("b.docx", 1), ("c.zip", 1)])
        self.client.post(url, {**base, "files": [upload("d.txt")], "remove_files": [self.topic.files.first().pk]})
        self.assertEqual([f.name for f in self.topic.files.all()], ["b.docx", "c.zip", "d.txt"])
        self.client.post(url, base)
        self.assertEqual(self.topic.files.count(), 3)
        self.login(self.s1)
        page = self.client.get(self.topic.get_absolute_url())
        for f in self.topic.files.all():
            self.assertContains(page, f.file.url)

    def test_cannot_remove_other_topics_file(self):
        other = TopicFile.objects.create(topic=self.ctx.t2, file=upload("x.txt"))
        TopicFile.objects.create(topic=self.topic, file=upload("y.txt"))
        self.login(self.teacher)
        self.client.post(reverse("courses:topic_edit", args=[self.topic.pk]), {"title": "T1", "remove_files": [other.pk]})
        self.assertTrue(TopicFile.objects.filter(pk=other.pk).exists())

    def test_create_and_duplicate(self):
        self.login(self.teacher)
        self.client.post(reverse("courses:topic_create", args=[self.ctx.m1.pk]), {"title": "Yangi", "files": [upload("a.pdf"), upload("b.pdf")]})
        self.client.post(reverse("courses:course_duplicate", args=[self.course.slug]))
        self.assertEqual([t.files.count() for t in Topic.objects.filter(title="Yangi")], [2, 2])


class DeadlineTests(FlowBase):
    def test_period(self):
        start = timezone.make_aware(datetime(2027, 1, 31, 10, 30))
        for amount, unit, day in ((1, "day", (2027, 2, 1)), (10, "day", (2027, 2, 10)), (2, "week", (2027, 2, 14)), (1, "month", (2027, 2, 28)), (12, "month", (2028, 1, 31))):
            end = timezone.localtime(add_period(start, amount, unit))
            self.assertEqual((end.year, end.month, end.day, end.hour, end.minute), (*day, 10, 30))

    def relative(self, amount=10, unit="day", opened_days_ago=0):
        long_ago = timezone.now() - timedelta(days=60)
        Assignment.objects.filter(pk=self.assignment.pk).update(due_amount=amount, due_unit=unit, due_date=None, created_at=long_ago)
        self.assignment.refresh_from_db()
        if opened_days_ago:
            TopicOpening.objects.create(student=self.s1, topic=self.topic, opened_at=timezone.now() - timedelta(days=opened_days_ago))

    def test_counted_from_first_opening_of_each_student(self):
        self.relative()
        self.assertIsNone(self.assignment.due_at(self.s1))
        due = self.item()["due"]
        self.assertAlmostEqual((due - timezone.now()).total_seconds(), 10 * 86400, delta=60)
        self.assertEqual(self.item()["due"], due)                                               # qayta ochish muddatni surmaydi
        self.assertIsNone(self.assignment.due_at(self.s2))

    def test_late_flag(self):
        self.relative(amount=3, opened_days_ago=5)
        self.send("assignment", files=[upload("a.py")])
        self.assertTrue(Submission.objects.get().is_late)
        self.send("assignment", files=[upload("a.py")], student=self.s2)
        self.assertFalse(Submission.objects.get(student=self.s2).is_late)

    def test_assignment_added_later_counts_from_its_creation(self):
        self.relative(amount=3, opened_days_ago=5)
        Assignment.objects.update(created_at=timezone.now())
        self.assignment.refresh_from_db()
        self.assertGreater(self.assignment.due_at(self.s1), timezone.now() + timedelta(days=2))

    def test_form(self):
        self.login(self.teacher)
        create = reverse("assessments:assignment_create", args=[self.course.slug]) + f"?tur=topic&mavzu={self.topic.pk}"
        self.assertEqual({"due_amount", "due_unit", "due_date"} & set(self.client.get(create).context["form"].fields), {"due_amount", "due_unit"})
        html = self.client.get(create).content.decode()          # son va birligi bitta maydon, birligi ikkinchi marta chiqmaydi
        self.assertEqual((html.count('class="duration"'), html.count('type="radio" name="due_unit"')), (1, 3))
        self.assertRegex(html, r'value="day"[^>]*checked')
        module = self.client.get(reverse("assessments:assignment_edit", args=[self.ctx.a1.pk]))
        self.assertEqual({"due_amount", "due_unit", "due_date"} & set(module.context["form"].fields), {"due_date"})
        c = self.assignment.criteria.first()
        data = {"title": "T", "description": "d", "pass_score": 10, "due_amount": 1, "due_unit": "month", "due_date": "2027-01-01", "required": "on",
                "criteria-TOTAL_FORMS": 1, "criteria-INITIAL_FORMS": 1, "criteria-0-id": c.pk, "criteria-0-name": "A", "criteria-0-max_score": 100}
        self.client.post(reverse("assessments:assignment_edit", args=[self.assignment.pk]), data)
        self.assignment.refresh_from_db()
        self.assertEqual((self.assignment.due_amount, self.assignment.due_unit, self.assignment.due_date), (1, "month", None))
        self.client.post(create, {**data, "due_amount": 0})
        self.assertFalse(Assignment.objects.filter(title="T", due_amount=0).exists())


class CoursePointsTests(FlowBase):
    def test_averages(self):
        self.assertEqual(course_points(self.course), {})
        self.send("question", "Javob")
        self.star("question", self.question, 5)
        grade_quiz(self.ctx.quiz1, self.s1, FakePost(answers(self.ctx.q1_items, [True, False])), timezone.now())
        grade_quiz(self.ctx.quiz1, self.s1, FakePost(answers(self.ctx.q1_items, [False, False])), timezone.now())     # eng yaxshisi olinadi
        self.assertEqual(item_scores(self.course), {self.s1.pk: {f"quiz-{self.ctx.quiz1.pk}": 50.0, f"question-{self.question.pk}": 100.0}})
        # mavzuda 2 element: savol 100, topshiriq hali yo'q (0); modul testi mavzu o'rtachasiga kirmaydi
        self.assertEqual(topic_points(self.course, self.s1), {self.s1.pk: {self.topic.pk: 50.0}})
        self.assertEqual(course_points(self.course), {self.s1.pk: 50.0})
        self.assertEqual(course_points(self.course, self.s2), {})
        mk_assignment(self.course, kind="topic", topic=self.course.modules.first().topics.exclude(pk=self.topic.pk).first())
        self.assertEqual(course_points(self.course), {self.s1.pk: 25.0})

    def test_shown_on_pages(self):
        self.send("question", "Javob")
        self.star("question", self.question, 4)
        self.login(self.s1)
        self.assertEqual(self.client.get(self.topic.get_absolute_url()).context["topic_points"], 40)
        course = self.client.get(self.course.get_absolute_url())
        self.assertEqual([t["points"] for t in course.context["outline"][0]["topics"] if t["topic"] == self.topic], [40])
        self.login(self.teacher)
        self.assertContains(self.client.get(reverse("courses:my_students")), "<strong>40</strong>", html=True)

    def test_empty_course(self):
        self.assertEqual(course_points(Course.objects.create(title="B", slug="b")), {})

    def test_maximum_is_not_asked(self):
        self.login(self.teacher)
        for url in (reverse("assessments:open_question_create", args=[self.topic.pk]),
                    reverse("assessments:quiz_create", args=[self.course.slug]) + f"?tur=topic&mavzu={self.topic.pk}"):
            self.assertNotIn("max_score", self.client.get(url).context["form"].fields)


class OpenRoomTests(FlowBase):
    """Xabarlar menyusidan bosilganda talaba mavzuning o'zidagi chatga o'tadi."""

    def open(self, room, user):
        self.login(user)
        return self.client.get(reverse("community:open_room", args=[room.pk]))

    def test_task_and_course_rooms(self):
        room = chat.item_room("assignment", self.assignment, self.s1)
        lesson = self.topic.get_absolute_url()
        self.assertRedirects(self.open(room, self.s1), f"{lesson}#topshiriq-assignment-{self.assignment.pk}/chat", fetch_redirect_response=False)
        general, page = chat.course_room(self.course, self.s1), "community:chat_room"
        self.assertRedirects(self.open(general, self.s1), reverse(page, args=[general.pk]), fetch_redirect_response=False)     # mavzusiz
        chat.send_message(general, self.s1, "Savol", topic_id=self.topic.pk)
        chat.send_message(general, self.teacher, "Javob")
        self.assertRedirects(self.open(general, self.s1), f"{lesson}#savol-chati", fetch_redirect_response=False)
        desk = reverse("assessments:desk_course", args=[self.course.slug])                                                      # o'qituvchi — baholash bo'limiga
        self.assertRedirects(self.open(general, self.teacher), f"{desk}?ish=chat&talaba={self.s1.pk}", fetch_redirect_response=False)
        self.assertEqual(self.open(general, self.s2).status_code, 403)
        self.login(self.s1)
        self.assertContains(self.client.get(reverse("community:inbox")), reverse("community:open_room", args=[general.pk]))

    def test_closed_topic_opens_plain_chat(self):
        room = chat.item_room("assignment", self.assignment, self.s1)
        self.course.is_published = False
        self.course.save()
        self.assertRedirects(self.open(room, self.s1), reverse("community:chat_room", args=[room.pk]), fetch_redirect_response=False)


class ScoreMigrationTests(TransactionTestCase):
    """Eski maksimal ballar 100 ga keltiriladi, o'tgan-o'tmagani o'zgarmaydi."""

    before, after = [("assessments", "0004_relative_due")], [("assessments", "0005_scores_out_of_100")]

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_scaling(self):
        teacher, a, b = mk_user("mt", "teacher"), mk_user("ma"), mk_user("mb")
        course = Course.objects.create(title="K", slug="k", teacher=teacher)
        topic = course.modules.create(title="M").topics.create(title="T")
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        get = executor.loader.project_state(self.before).apps.get_model

        def make(model, /, **kw):
            return get("assessments", model).objects.create(**kw)

        quiz = make("Quiz", course_id=course.pk, title="Q", max_score=50, pass_score=30)
        attempt = make("Attempt", quiz=quiz, student_id=a.pk, score=37.5, percent=75, passed=True)
        question = make("OpenQuestion", course_id=course.pk, topic_id=topic.pk, text="?", max_score=7, pass_score=4)
        answers_ = [make("OpenAnswer", question=question, student_id=u.pk, text="x", status="graded", score=s, passed=p) for u, s, p in ((a, 4, True), (b, 3, False))]
        work = make("Assignment", course_id=course.pk, title="A", description="d", max_score=30, pass_score=20)
        criteria = [make("RubricCriterion", assignment=work, name=str(n), max_score=10) for n in range(3)]
        subs = []
        for scores, passed in (((10, 10, 0), True), ((10, 9, 0), False), ((10, 10, 10), True)):
            sub = make("Submission", assignment=work, student_id=a.pk, status="graded", total_score=sum(scores), passed=passed)
            for c, s in zip(criteria, scores):
                make("SubmissionScore", submission=sub, criterion=c, score=s)
            subs.append(sub)
        full = make("Assignment", course_id=course.pk, title="B", description="d", max_score=100, pass_score=55)

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        for obj in (quiz, attempt, question, work, full, *answers_, *criteria, *subs):
            obj.refresh_from_db()
        self.assertEqual((quiz.max_score, quiz.pass_score, attempt.score), (100, 60, 75))
        self.assertEqual((question.max_score, question.pass_score, [x.score for x in answers_]), (100, 57, [57, 43]))
        self.assertEqual((work.max_score, work.pass_score, [c.max_score for c in criteria]), (100, 67, [34, 33, 33]))
        self.assertEqual([s.total_score for s in subs], [67, 63, 100])
        for sub in subs:
            rows = list(sub.scores.order_by("criterion_id"))
            self.assertEqual(sum(r.score for r in rows), sub.total_score)
            self.assertTrue(all(r.score <= c.max_score for r, c in zip(rows, criteria)))
        self.assertEqual((full.max_score, full.pass_score), (100, 55))


class MigrationTests(TransactionTestCase):
    """Eski ma'lumot ko'chishi: mavzu chatlari kurs chatiga, mavzuning yagona fayli ro'yxatga."""

    before = [("community", "0003_item_rooms"), ("courses", "0004_course_extra_data"), ("assessments", "0003_rich_content")]

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_rooms_and_files(self):
        from community.models import ChatReadState
        teacher, student = mk_user("mt", "teacher"), mk_user("ms")
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old = executor.loader.project_state(self.before).apps
        get = old.get_model
        course = get("courses", "Course").objects.create(title="K", slug="k", teacher_id=teacher.pk)
        module = get("courses", "Module").objects.create(course=course, title="M")
        t1, t2, t3 = (get("courses", "Topic").objects.create(module=module, title=t, attachment="topics/a.pdf" if t == "A" else "") for t in "ABC")
        Room, Message, Read = get("community", "ChatRoom"), get("community", "ChatMessage"), get("community", "ChatReadState")
        r1, r2, _ = (Room.objects.create(kind="topic", topic=t, student_id=student.pk) for t in (t1, t2, t3))
        m1 = Message.objects.create(room=r1, sender_id=student.pk, body="1")
        Message.objects.create(room=r2, sender_id=student.pk, body="2")
        m3 = Message.objects.create(room=r1, sender_id=teacher.pk, body="3")
        Read.objects.create(room=r1, user_id=teacher.pk, last_message_id=m3.pk)          # r2 dagi m2 hali o'qilmagan
        Read.objects.create(room=r1, user_id=student.pk, last_message_id=m3.pk)

        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        room = ChatRoom.objects.get()
        self.assertEqual((room.kind, room.course_id, room.student_id), ("course", course.pk, student.pk))
        self.assertEqual([(m.body, m.topic_id) for m in room.messages.all()], [("1", t1.pk), ("2", t2.pk), ("3", t1.pk)])
        reads = dict(ChatReadState.objects.values_list("user_id", "last_message_id"))
        self.assertEqual(reads, {teacher.pk: m1.pk, student.pk: m3.pk})
        self.assertEqual([(f.topic_id, f.name, f.file.name) for f in TopicFile.objects.all()], [(t1.pk, "a.pdf", "topics/a.pdf")])

        MigrationExecutor(connection).migrate(self.before)                          # orqaga ham qaytadi
        self.assertEqual(list(Message.objects.order_by("id").values_list("room__topic", flat=True)), [t1.pk, t2.pk, t1.pk])
        self.assertEqual(get("courses", "Topic").objects.get(pk=t1.pk).attachment.name, "topics/a.pdf")
