"""Dars ostidagi topshiriqlar: raqamli menyu, har bir topshiriq chati va 5 yulduzli baho."""
from types import SimpleNamespace

from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlatformSettings
from assessments.grading import grade_quiz
from assessments.models import OpenAnswer, OpenQuestion, Submission
from assessments.services import split_by_criteria, stars_to_score
from community import chat
from community.models import ChatRoom, Notification

from .helpers import BaseTest, FakePost, answers, enroll, full_course, mk_assignment, mk_quiz, mk_user, pass_pretest


class StarMathTests(TestCase):
    def test_stars_to_score(self):
        self.assertEqual([stars_to_score(n, 100) for n in range(1, 6)], [20, 40, 60, 80, 100])
        self.assertEqual([stars_to_score(n, 7) for n in range(1, 6)], [1, 3, 4, 6, 7])

    def test_split_keeps_total_and_limits(self):
        for maxima in ([40, 30, 30], [1, 1, 1], [7, 13, 5, 2], [0, 10]):
            criteria = [SimpleNamespace(max_score=m) for m in maxima]
            for total in range(sum(maxima) + 1):
                got = split_by_criteria(criteria, total)
                self.assertEqual(sum(got), total)
                self.assertTrue(all(0 <= s <= m for s, m in zip(got, maxima)), (maxima, total, got))

    def test_star_display_share(self):
        def render(score, top):
            return Template("{% load ui %}{% stars s m %}").render(Context({"s": score, "m": top}))
        self.assertIn("--lit:76%", render(76, 100))
        self.assertIn("5 yulduzdan 3,8", render(76, 100))
        self.assertIn("--lit:0%", render(None, 100))
        self.assertIn("Hali baholanmagan", render(None, 100))


class LessonTaskBase(BaseTest):
    def setUp(self):
        self.teacher, self.teacher2, self.admin = mk_user("t1", "teacher"), mk_user("t2", "teacher"), mk_user("boss", "admin")
        self.s1, self.s2, self.outsider = mk_user("s1"), mk_user("s2"), mk_user("s3")
        self.ctx = full_course(self.teacher)
        self.course, self.topic = self.ctx.course, self.ctx.t1
        for s in (self.s1, self.s2):
            enroll(self.course, s)
            pass_pretest(self.ctx, s)
        self.quiz, self.quiz_items = mk_quiz(self.course, kind="topic", topic=self.topic)
        self.assignment = mk_assignment(self.course, kind="topic", topic=self.topic)
        self.question = OpenQuestion.objects.create(course=self.course, topic=self.topic, text="Sikl nima?", max_score=10, pass_score=6)

    def url(self, name, kind, item, student=None):
        return reverse(f"courses:{name}", args=[kind, item.pk] + ([student.pk] if student else []))

    def answer(self, student, text="Takrorlash"):
        return OpenAnswer.objects.create(question=self.question, student=student, text=text)

    def submit(self, student):
        return Submission.objects.create(assignment=self.assignment, student=student, method="github", github_url="https://github.com/a/b")

    def grade(self, kind, item, student, stars, **extra):
        page = self.client.get(self.url("task_review", kind, item, student))
        data = {"stars": stars, "work": page.context.get("version", ""), **extra}
        return self.client.post(self.url("task_grade", kind, item, student), data)


class StudentTaskTests(LessonTaskBase):
    def test_numbered_menu_on_lesson_page(self):
        self.login(self.s1)
        resp = self.client.get(self.topic.get_absolute_url())
        keys = [(i["n"], i["key"]) for i in resp.context["items"]]
        self.assertEqual(keys, [(1, f"quiz-{self.quiz.pk}"), (2, f"assignment-{self.assignment.pk}"), (3, f"question-{self.question.pk}")])
        for n in (1, 2, 3):
            self.assertContains(resp, f"{n}-topşiriq")
        self.assertEqual(ChatRoom.objects.filter(kind="item").count(), 0)      # chat faqat ochilganda yaratiladi

    def test_each_task_has_its_own_chat(self):
        self.login(self.s1)
        for kind, item in (("quiz", self.quiz), ("assignment", self.assignment), ("question", self.question)):
            for _ in range(2):
                self.assertContains(self.client.get(self.url("task_chat", kind, item)), "data-chat")
        rooms = ChatRoom.objects.filter(kind="item", student=self.s1)
        self.assertEqual(rooms.count(), 3)
        self.assertEqual({r.topic_id for r in rooms}, {self.topic.pk})

    def test_chat_access(self):
        url = self.url("task_chat", "question", self.question)
        self.login(self.outsider)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.login(self.teacher)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.login(self.s1)
        self.assertEqual(self.client.get(self.url("task_chat", "boshqa", self.question)).status_code, 404)
        self.assertEqual(self.client.get(self.url("task_chat", "assignment", self.ctx.a1)).status_code, 404)   # modul topshirig'i
        s = PlatformSettings.get()
        s.chat_enabled = False
        s.save()
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_locked_topic_has_no_chat(self):
        q = OpenQuestion.objects.create(course=self.course, topic=self.ctx.t2, text="?")
        self.login(self.s1)
        self.assertEqual(self.client.get(self.url("task_chat", "question", q)).status_code, 403)

    def test_unread_shown_on_task_tab(self):
        room = chat.item_room("question", self.question, self.s1)
        chat.send_message(room, self.teacher, "Yana urinib ko'ring")
        self.assertEqual((chat.unread_count(self.s1), chat.unread_count(self.s2)), (1, 0))
        self.login(self.s1)
        items = self.client.get(self.topic.get_absolute_url()).context["items"]
        self.assertEqual([i["unread"] for i in items], [0, 0, 1])

    def test_answer_returns_to_same_task(self):
        self.login(self.s1)
        resp = self.client.post(reverse("assessments:open_answer_submit", args=[self.question.pk]), {"text": "Javob"})
        self.assertEqual(resp.url, f"{self.topic.get_absolute_url()}#topshiriq-question-{self.question.pk}")


class TeacherTaskTests(LessonTaskBase):
    def staff(self):
        return self.client.get(self.topic.get_absolute_url()).context.get("staff_items")

    def test_lists_students_with_work_or_messages(self):
        self.answer(self.s1)
        chat.send_message(chat.item_room("question", self.question, self.s2), self.s2, "Takrorlash")
        chat.send_message(chat.item_room("assignment", self.assignment, self.s2), self.s2, "Savolim bor")
        grade_quiz(self.quiz, self.s1, FakePost(answers(self.quiz_items, [True, False])), timezone.now())
        self.login(self.teacher)
        quiz, assignment, question = self.staff()
        self.assertEqual([(r["student"], r["score"]) for r in quiz["rows"]], [(self.s1, 50)])
        self.assertEqual([(r["student"], r["status"]) for r in assignment["rows"]], [(self.s2, "none")])   # gap — ish emas
        self.assertEqual([(r["student"], r["status"], r["unread"]) for r in question["rows"]],
                         [(self.s2, "pending", 1), (self.s1, "pending", 0)])
        self.assertEqual((question["pending"], question["unread"]), (2, 1))

    def test_star_grade_for_open_answer(self):
        self.answer(self.s1)
        self.login(self.teacher)
        resp = self.grade("question", self.question, self.s1, 4, comment="Yaxshi")
        self.assertContains(resp, "--lit:80%")
        a = OpenAnswer.objects.get()
        self.assertEqual((a.score, a.passed, a.status, a.feedback, a.graded_by), (8, True, "graded", "Yaxshi", self.teacher))
        self.assertTrue(Notification.objects.filter(user=self.s1, text__contains="8/10").exists())
        self.grade("question", self.question, self.s1, 2)                       # izohsiz qayta baholash avvalgi izohni saqlaydi
        a.refresh_from_db()
        self.assertEqual((a.score, a.passed, a.feedback), (4, False, "Yaxshi"))
        self.login(self.s1)
        self.assertContains(self.client.get(self.topic.get_absolute_url()), "--lit:40%")

    def test_star_grade_for_assignment_fills_rubric(self):
        sub = self.submit(self.s1)
        self.login(self.teacher)
        self.assertEqual(self.grade("assignment", self.assignment, self.s1, 3).status_code, 200)
        sub.refresh_from_db()
        self.assertEqual((sub.total_score, sub.percent, sub.passed, sub.status), (60, 60, True, "graded"))
        self.assertEqual([s.score for s in sub.scores.all()], [24, 18, 18])

    def test_invalid_grades_rejected(self):
        self.answer(self.s1)
        self.login(self.teacher)
        for stars in ("", "0", "6", "abc"):
            self.assertEqual(self.grade("question", self.question, self.s1, stars).status_code, 400, stars)
        self.assertEqual(self.grade("question", self.question, self.s2, 5).status_code, 400)       # ish yo'q
        grade_quiz(self.quiz, self.s1, FakePost(answers(self.quiz_items, [True, False])), timezone.now())
        self.assertEqual(self.grade("quiz", self.quiz, self.s1, 5).status_code, 400)               # test avtomatik
        self.assertIsNone(OpenAnswer.objects.get().score)

    def test_cannot_grade_work_teacher_has_not_seen(self):
        self.answer(self.s1)
        self.login(self.teacher)
        version = self.client.get(self.url("task_review", "question", self.question, self.s1)).context["version"]
        a = OpenAnswer.objects.get()
        a.text = "Yangi javob"
        a.save()
        resp = self.client.post(self.url("task_grade", "question", self.question, self.s1), {"stars": 5, "work": version})
        self.assertEqual(resp.status_code, 409)

    def test_permissions(self):
        self.answer(self.s1)
        review = self.url("task_review", "question", self.question, self.s1)
        grade = self.url("task_grade", "question", self.question, self.s1)
        for user in (self.s1, self.s2, self.teacher2):
            self.login(user)
            self.assertEqual(self.client.get(review).status_code, 403)
            self.assertEqual(self.client.post(grade, {"stars": 5}).status_code, 403)
        self.login(self.teacher2)
        self.assertIsNone(self.staff())
        self.login(self.admin)
        self.assertContains(self.client.get(review), "data-star-form")
        self.assertEqual(self.client.get(self.url("task_review", "question", self.question, self.outsider)).status_code, 404)

    def test_assigned_responder_chats_but_does_not_grade(self):
        self.answer(self.s1, "Maxfiy javob")
        self.course.chat_responders.set([self.teacher2])
        review = self.url("task_review", "question", self.question, self.s1)
        self.login(self.teacher2)
        resp = self.client.get(review)
        self.assertContains(resp, "data-chat")
        self.assertNotContains(resp, "data-star-form")
        self.assertNotContains(resp, "Maxfiy javob")
        self.assertEqual(self.client.post(self.url("task_grade", "question", self.question, self.s1), {"stars": 5}).status_code, 403)
        self.login(self.teacher)                                                 # kurs o'qituvchisi baholaydi, lekin chatga kirmaydi
        resp = self.client.get(review)
        self.assertContains(resp, "data-star-form")
        self.assertNotContains(resp, "data-chat ")

    def test_inbox_room_links_back_to_task(self):
        room = chat.item_room("assignment", self.assignment, self.s1)
        chat.send_message(room, self.s1, "Salom")
        self.login(self.teacher)
        self.assertContains(self.client.get(reverse("community:inbox")), f"S1 Test · {self.assignment.title}")
        self.assertContains(self.client.get(reverse("community:chat_room", args=[room.pk])),
                            f"#topshiriq-assignment-{self.assignment.pk}/{self.s1.pk}")


class CourseSidebarTests(LessonTaskBase):
    def links(self, url):
        """Chap menyu: {nomi: (havola, ochiqmi)} — faqat sidebar.html kontekstidan."""
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        nav = next(c for c in resp.context if "modules" in c and "show_progress" in c)
        rows = nav["pretest"] + [x for m in nav["modules"] for x in m["links"]] + nav["final"]
        return resp, {x["title"]: (x["url"], x["active"]) for x in rows}

    def test_student_menu_respects_progressive_unlocking(self):
        self.login(self.s1)
        resp, links = self.links(self.topic.get_absolute_url())
        self.assertEqual(links["T1"], (self.topic.get_absolute_url(), True))
        for locked in ("T2", "T3", self.ctx.quiz1.title, self.ctx.final.title):
            self.assertEqual(links[locked], ("", False), locked)
        self.assertNotContains(resp, f'href="{self.ctx.t2.get_absolute_url()}"')

    def test_topic_task_pages_highlight_their_topic(self):
        self.login(self.s1)
        self.assertTrue(self.links(self.quiz.get_absolute_url())[1]["T1"][1])
        self.assertRedirects(self.client.get(self.assignment.get_absolute_url()),        # topshiriq dars ostidagi chatdan yuboriladi
                             f"{self.topic.get_absolute_url()}#topshiriq-assignment-{self.assignment.pk}")

    def test_teacher_menu_is_fully_open(self):
        self.login(self.teacher)
        _, links = self.links(self.topic.get_absolute_url())
        self.assertTrue(all(url for url, _ in links.values()))
        self.assertTrue(self.links(self.ctx.quiz1.get_absolute_url())[1][self.ctx.quiz1.title][1])
        self.links(self.ctx.final.get_absolute_url())

    def test_other_teacher_sees_topics_only(self):
        self.login(self.teacher2)
        _, links = self.links(self.topic.get_absolute_url())
        self.assertEqual(set(links), {"T1", "T2", "T3"})
