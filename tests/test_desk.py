"""Baholash bo'limi: kurslar, bo'limlar menyusi, tekshirish navbati, ochilgan ish va chat, huquqlar."""
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlatformSettings
from assessments.grading import grade_quiz
from assessments.models import Submission
from assessments.services import process_submission
from community import chat
from community.models import ChatRoom, Notification
from courses.models import Course, Enrollment, StudentGroup
from design.models import NavItem

from .helpers import FakePost, answers, enroll, full_course, mk_user
from .test_lesson_tasks import LessonTaskBase


class DeskBase(LessonTaskBase):
    def open(self, user=None, course=None, **params):
        self.login(user or self.teacher)
        return self.client.get(reverse("assessments:desk_course", args=[(course or self.course).slug]), params)

    def rows(self, resp):
        return [(r["key"], r["student"], r["status"], r["unread"]) for r in resp.context["rows"]]

    def nav(self, resp):
        c = resp.context
        links = c["top"] + [x for m in c["modules"] for x in m["links"]] + ([c["final"]] if c["final"] else [])
        return {x["key"]: (x["pending"], x["unread"]) for x in links}

    def key(self, item):
        kind = {"Quiz": "quiz", "Assignment": "assignment", "OpenQuestion": "question"}[type(item).__name__]
        return f"{kind}-{item.pk}"


class DeskPageTests(DeskBase):
    def test_menu_has_only_graded_sections_with_counts(self):
        self.answer(self.s1)
        self.submit(self.s2)
        Submission.objects.create(assignment=self.ctx.final, student=self.s1, method="github")
        chat.send_message(chat.course_room(self.course, self.s1), self.s1, "Savolim bor")
        nav = self.nav(self.open())
        self.assertEqual(nav, {"navbat": (3, 0), "savollar": (0, 1), f"mavzu-{self.topic.pk}": (2, 0),
                               f"modul-{self.ctx.m1.pk}": (0, 0), "yakuniy": (1, 0)})       # T2 va T3 da baholanadigan narsa yo'q

    def test_queue_oldest_first_then_messages(self):
        self.submit(self.s2)
        self.answer(self.s1)
        room = chat.item_room("assignment", self.assignment, self.s1)
        chat.send_message(room, self.s1, "Tushunmadim")
        a, q = self.key(self.assignment), self.key(self.question)
        self.assertEqual(self.rows(self.open()), [(a, self.s2, "pending", 0), (q, self.s1, "pending", 0), (a, self.s1, "none", 1)])

    def test_topic_section_lists_every_kind_and_filters(self):
        grade_quiz(self.quiz, self.s1, FakePost(answers(self.quiz_items, [True, False])), timezone.now())
        self.answer(self.s1)
        section = {"b": f"mavzu-{self.topic.pk}"}
        quiz, q = self.key(self.quiz), self.key(self.question)
        resp = self.open(**section)
        self.assertEqual(self.rows(resp), [(quiz, self.s1, "failed", 0), (q, self.s1, "pending", 0)])
        self.assertEqual([c["n"] for c in resp.context["chips"]], [2, 1, 1])
        self.assertEqual(self.rows(self.open(**section, holat="kutmoqda")), [(q, self.s1, "pending", 0)])
        self.assertEqual(self.rows(self.open(**section, holat="baholangan")), [(quiz, self.s1, "failed", 0)])
        self.assertEqual(len(self.rows(self.open(**section, q="s1 t"))), 2)
        self.assertContains(self.open(**section, q="yoq"), "Bunday talaba topilmadi")

    def test_pretest_is_not_graded_here(self):
        self.assertNotIn(self.key(self.ctx.pre), [k for k, *_ in self.rows(self.open(b="yakuniy"))])

    def test_unknown_section_falls_back_to_queue(self):
        self.assertEqual(self.open(b="mavzu-999999").context["section"]["key"], "navbat")

    def test_latest_submission_counts(self):
        old = self.submit(self.s1)
        old.status, old.total_score, old.passed = "graded", 30, False
        old.save()
        self.submit(self.s1)
        self.assertEqual(self.rows(self.open()), [(self.key(self.assignment), self.s1, "pending", 0)])

    def test_long_list_is_cut(self):
        self.answer(self.s1)
        self.answer(self.s2)
        with mock.patch("assessments.desk.PAGE", 1):
            resp = self.open()
        self.assertEqual(len(resp.context["rows"]), 1)
        self.assertEqual(len(self.client.get(reverse("assessments:desk_course", args=[self.course.slug]) + resp.context["more_url"]).context["rows"]), 2)

    def test_queries_do_not_grow_with_students(self):
        self.answer(self.s1)
        self.open()
        with CaptureQueriesContext(connection, ) as before:
            self.open()
        for n in range(5):
            s = mk_user(f"extra{n}")
            enroll(self.course, s)
            self.answer(s)
            self.submit(s)
            chat.send_message(chat.course_room(self.course, s), s, "Salom")
        with CaptureQueriesContext(connection) as after:
            self.open()
        self.assertLessEqual(len(after), len(before) + 1)


class DeskWorkTests(DeskBase):
    def test_open_answer_shows_question_grade_form_and_chat(self):
        self.answer(self.s1, "Takrorlash degani")
        resp = self.open(ish=self.key(self.question), talaba=self.s1.pk)
        for text in ("Sikl nima?", "Takrorlash degani", "data-star-form", "data-chat "):
            self.assertContains(resp, text)
        self.assertEqual(resp.context["section"]["key"], f"mavzu-{self.topic.pk}")       # bo'lim ishdan aniqlanadi

    def test_opening_marks_chat_read(self):
        chat.send_message(chat.item_room("question", self.question, self.s1), self.s1, "Takrorlash")
        self.assertEqual(self.nav(self.open())["navbat"], (0, 1))
        self.assertEqual(self.nav(self.open(ish=self.key(self.question), talaba=self.s1.pk))["navbat"], (0, 0))

    def test_final_and_module_work_graded_here_with_course_chat(self):
        for item in (self.ctx.a1, self.ctx.final):
            sub = Submission.objects.create(assignment=item, student=self.s1, method="github")
            resp = self.open(ish=self.key(item), talaba=self.s1.pk)
            self.assertEqual(resp.context["room"], chat.course_room(self.course, self.s1))
            self.assertEqual(self.grade("assignment", item, self.s1, 5).status_code, 200)
            sub.refresh_from_db()
            self.assertEqual((sub.status, sub.total_score), ("graded", 100))
        self.login(self.s1)                                                      # talabaning dars chati avvalgidek faqat mavzuda
        self.assertEqual(self.client.get(self.url("task_chat", "assignment", self.ctx.final)).status_code, 404)

    def test_course_chat(self):
        room = chat.course_room(self.course, self.s1)
        chat.send_message(room, self.s1, "Dars qachon?")
        self.assertEqual([(r["student"], r["unread"]) for r in self.open(b="savollar").context["rows"]], [(self.s1, 1)])
        resp = self.open(ish="chat", talaba=self.s1.pk)
        self.assertContains(resp, f'data-room="{room.pk}"')
        self.assertEqual((resp.context["section"]["key"], resp.context["section"]["unread"]), ("savollar", 0))

    def test_next_leads_to_waiting_work(self):
        self.answer(self.s1)
        self.submit(self.s2)
        section = f"mavzu-{self.topic.pk}"
        resp = self.open(b=section, ish=self.key(self.question), talaba=self.s1.pk)
        self.assertIn(f"ish={self.key(self.assignment)}&talaba={self.s2.pk}", resp.context["next_url"])
        self.grade("assignment", self.assignment, self.s2, 5)
        self.assertEqual(self.open(b=section, ish=self.key(self.question), talaba=self.s1.pk).context["next_url"], "")

    def test_bad_addresses(self):
        self.answer(self.s1)
        other = Course.objects.create(title="Boshqa", slug="boshqa", teacher=self.teacher)
        q = self.key(self.question)
        for params in ({"ish": q}, {"ish": q, "talaba": "x"}, {"ish": "question-x", "talaba": self.s1.pk}, {"ish": "boshqa-1", "talaba": self.s1.pk},
                       {"ish": q, "talaba": self.outsider.pk}, {"ish": "chat", "talaba": self.outsider.pk}):
            self.assertEqual(self.open(**params).status_code, 404, params)
        self.assertEqual(self.open(course=other, ish=q, talaba=self.s1.pk).status_code, 404)

    def test_notifications_and_chat_lead_to_desk(self):
        process_submission(self.submit(self.s1))
        url = f"{reverse('assessments:desk_course', args=[self.course.slug])}?ish={self.key(self.assignment)}&talaba={self.s1.pk}"
        self.assertEqual(Notification.objects.filter(user=self.teacher).latest("id").url, url)
        room = chat.item_room("assignment", self.assignment, self.s1)
        with mock.patch("community.chat.push_user") as push:
            chat.send_message(room, self.s1, "Salom")
        sent = {c.args[0]: c.args[1] for c in push.call_args_list if c.args[1]["kind"] == "chat"}
        self.assertEqual(sent[self.teacher.pk]["course"], self.course.pk)
        self.login(self.teacher)
        self.assertRedirects(self.client.get(sent[self.teacher.pk]["url"]), url)

    def test_exact_score(self):
        self.submit(self.s1)
        self.answer(self.s1)
        for kind, item, score in (("assignment", self.assignment, 73), ("question", self.question, 7)):
            for bad in ("", "-1", "101", "7.5", "abc"):
                self.login(self.teacher)
                self.assertEqual(self.grade(kind, item, self.s1, "", score=bad).status_code, 400, bad)
            self.assertContains(self.grade(kind, item, self.s1, "", score=score), f"{score}/{item.max_score}")
        self.assertEqual(sum(s.score for s in Submission.objects.get().scores.all()), 73)


class DeskAccessTests(DeskBase):
    def test_who_can_enter(self):
        self.answer(self.s1)
        for user, code in ((self.s1, 403), (self.teacher2, 403), (self.teacher, 200), (self.admin, 200)):
            self.assertEqual(self.open(user).status_code, code, user)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("assessments:desk")).status_code, 302)

    def test_responder_sees_chats_but_not_grades(self):
        self.answer(self.s1, "Maxfiy javob")
        chat.send_message(chat.course_room(self.course, self.s2), self.s2, "Salom")
        self.course.chat_responders.set([self.teacher2])
        resp = self.open(self.teacher2)
        self.assertEqual((self.nav(resp)["navbat"], self.nav(resp)["savollar"]), ((0, 0), (0, 1)))
        self.assertNotContains(self.open(self.teacher2, ish=self.key(self.question), talaba=self.s1.pk), "Maxfiy javob")
        self.assertNotIn("savollar", self.nav(self.open()))                       # o'qituvchi baholaydi, chatga kirmaydi
        self.assertEqual(self.open(ish="chat", talaba=self.s2.pk).status_code, 403)

    def test_admin_queue_ignores_messages_answered_by_teacher(self):
        chat.send_message(chat.course_room(self.course, self.s1), self.s1, "Salom")
        self.assertEqual(self.nav(self.open(self.admin))["savollar"], (0, 0))
        self.assertEqual(len(self.open(self.admin, b="savollar").context["rows"]), 1)

    def test_chat_off_leaves_grading(self):
        s = PlatformSettings.get()
        s.chat_enabled = False
        s.save()
        self.answer(self.s1)
        resp = self.open(ish=self.key(self.question), talaba=self.s1.pk)
        self.assertContains(resp, "data-star-form")
        self.assertNotIn("savollar", self.nav(resp))
        self.course.chat_responders.set([self.teacher2])
        self.assertEqual(self.open(self.teacher2).status_code, 403)

    def test_group_teachers_see_own_students(self):
        """Guruhlar bo'linganda har kim o'z talabalarini ko'radi: ish, chat, hisob va kurslar ro'yxatida."""
        for s in (self.s1, self.s2):
            self.answer(s)
            chat.send_message(chat.course_room(self.course, s), s, "Salom")
        self.course.co_teachers.add(self.teacher2)
        self.course.groups_divided = True
        self.course.save()
        group = StudentGroup.objects.create(course=self.course, name="A")
        group.teachers.add(self.teacher2)
        Enrollment.objects.filter(student=self.s1).update(group=group)
        own = self.open(self.teacher2)
        self.assertEqual((self.nav(own)["navbat"], self.nav(own)["savollar"]), ((1, 0), (0, 1)))
        self.assertEqual([r["student"] for r in own.context["rows"]], [self.s1])
        self.assertContains(self.open(self.teacher2, ish=self.key(self.question), talaba=self.s1.pk), "data-star-form")
        for key in (self.key(self.question), "chat"):
            self.assertEqual(self.open(self.teacher2, ish=key, talaba=self.s2.pk).status_code, 403)
        main = self.nav(self.open())                                               # asosiy o'qituvchi hamma ishni ko'radi, o'z talabalariga javob beradi
        self.assertEqual((main["navbat"], main["savollar"]), ((2, 0), (0, 1)))
        full_course(self.teacher2, slug="ikkinchi")
        self.login(self.teacher2)
        rows = self.client.get(reverse("assessments:desk")).context["rows"]
        self.assertEqual([(r["pending"], r["unread"]) for r in rows], [(1, 1), (0, 0)])

    def test_removed_student_leaves_the_queue(self):
        self.answer(self.s1)
        Enrollment.objects.filter(student=self.s1).update(access=Enrollment.Access.BLOCKED)
        self.assertEqual(self.rows(self.open()), [])

    def test_course_list(self):
        index = reverse("assessments:desk")
        self.login(self.teacher)
        self.assertRedirects(self.client.get(index), reverse("assessments:desk_course", args=[self.course.slug]))        # bitta kurs
        full_course(self.teacher2, slug="begona")
        second = full_course(self.teacher, slug="ikkinchi").course
        enroll(second, self.s1)
        Submission.objects.create(assignment=second.assignments.first(), student=self.s1, method="github")
        self.answer(self.outsider)                                                # kursga yozilmagan — hisobga kirmaydi
        rows = self.client.get(index).context["rows"]
        self.assertEqual([(r["course"], r["pending"]) for r in rows], [(second, 1), (self.course, 0)])
        self.login(self.admin)
        self.assertEqual(len(self.client.get(index).context["rows"]), 3)

    def test_menu_item(self):
        item = NavItem.objects.get(route="assessments:desk")
        self.assertEqual((item.show_student, item.show_teacher, item.show_admin), (False, True, True))
        self.login(self.teacher)
        self.assertContains(self.client.get(self.topic.get_absolute_url()), f"?b=mavzu-{self.topic.pk}")
        self.assertEqual(ChatRoom.objects.count(), 0)
