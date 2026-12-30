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

from .helpers import FakePost, answers, enroll, full_course, mk_user, zip_upload, work_room
from .test_lesson_tasks import LessonTaskBase


class DeskBase(LessonTaskBase):
    def open(self, user=None, course=None, **params):
        self.login(user or self.teacher)
        return self.client.get(reverse("assessments:desk_course", args=[(course or self.course).slug]), params)

    def rows(self, resp):
        return [(r["key"], r["student"], r["status"], r["unread"]) for r in resp.context["rows"]]

    def nav(self, resp):
        c = resp.context
        return {x["key"]: (x["pending"], x["unread"]) for x in c["top"]}

    def key(self, item):
        kind = {"Quiz": "quiz", "Assignment": "assignment", "OpenQuestion": "question"}[type(item).__name__]
        return f"{kind}-{item.pk}"


class DeskPageTests(DeskBase):
    def test_menu_has_queue_and_questions_only(self):
        self.answer(self.s1)
        self.submit(self.s2)
        Submission.objects.create(assignment=self.ctx.final, student=self.s1, method="github")
        chat.send_message(work_room(self.course, self.s1), self.s1, "Savolim bor")
        page = self.open()
        self.assertEqual(self.nav(page), {"navbat": (3, 0), "savollar": (0, 1)})
        self.assertNotContains(page, "?b=mavzu")                             # kursning mavzulari menyuda chiqmaydi

    def test_course_is_a_filter(self):
        """Kurs tanlansa menyu o'zgarmaydi: faqat ro'yxat shu kurs bo'yicha qoladi, ochiq turgan bo'lim saqlanadi."""
        second = full_course(self.teacher, slug="ikkinchi").course
        enroll(second, self.s2)
        self.answer(self.s1)
        Submission.objects.create(assignment=second.assignments.first(), student=self.s2, method="github")
        chat.send_message(work_room(second, self.s2), self.s2, "Savol")
        index = reverse("assessments:desk")
        self.login(self.teacher)
        every, one = self.client.get(index), self.open(course=second)
        self.assertEqual([len(p.context["rows"]) for p in (every, one)], [2, 1])
        counts = {None: (0, 0), self.course.pk: (1, 0), second.pk: (1, 1)}
        for page, chosen in ((every, None), (one, second)):
            self.assertEqual({x["key"]: (x["pending"], x["unread"]) for x in page.context["course_links"]}, counts)
            self.assertEqual(page.context["course"], chosen)
            self.assertContains(page, 'aria-current="true"><span aria-hidden="true">')
        self.assertEqual((self.nav(one)["navbat"], self.nav(one)["savollar"]), ((1, 0), (0, 1)))
        self.assertEqual(self.nav(self.open())["savollar"], (0, 0))
        links = self.open(b="savollar").context["course_links"]
        self.assertTrue(all(x["url"].endswith("?b=savollar") for x in links))

    def test_waiting_by_date_on_top_graded_below(self):
        self.submit(self.s2)
        self.answer(self.s1)
        self.submit(self.s1)
        a, q = self.key(self.assignment), self.key(self.question)
        self.assertEqual(self.rows(self.open()), [(a, self.s2, "pending", 0), (q, self.s1, "pending", 0), (a, self.s1, "pending", 0)])
        self.grade("assignment", self.assignment, self.s2, 5)
        self.assertEqual(self.rows(self.open()), [(q, self.s1, "pending", 0), (a, self.s1, "pending", 0), (a, self.s2, "passed", 0)])
        self.grade("question", self.question, self.s1, 1)
        resp = self.open()
        self.assertEqual(self.rows(resp), [(a, self.s1, "pending", 0), (q, self.s1, "failed", 0), (a, self.s2, "passed", 0)])      # oxirgi baholangani birinchi
        self.assertEqual([len(g["rows"]) for g in resp.context["groups"]], [1, 2])

    def test_questions_are_separate_from_works(self):
        chat.send_message(chat.item_room("assignment", self.assignment, self.s1), self.s1, "Tushunmadim")
        chat.send_message(work_room(self.course, self.s2), self.s2, "Dars qachon?")
        self.assertEqual(self.rows(self.open()), [])
        resp = self.open(b="savollar")
        self.assertEqual(self.rows(resp), [(self.key(self.ctx.final), self.s2, "none", 1), (self.key(self.assignment), self.s1, "none", 1)])
        self.assertContains(resp, "Tushunmadim")
        self.open(ish=self.key(self.ctx.final), talaba=self.s2.pk)                                   # o'qilgani pastga tushadi
        self.assertEqual([r[1] for r in self.rows(self.open(b="savollar"))], [self.s1, self.s2])
        self.assertEqual([r[1] for r in self.rows(self.open(b="savollar", q="s2"))], [self.s2])

    def test_filters_and_quiz_results(self):
        grade_quiz(self.quiz, self.s1, FakePost(answers(self.quiz_items, [True, False])), timezone.now())
        self.answer(self.s1)
        self.submit(self.s1)
        self.login(self.teacher)
        self.grade("assignment", self.assignment, self.s1, 5)
        quiz, q, a = self.key(self.quiz), self.key(self.question), self.key(self.assignment)
        resp = self.open()
        self.assertEqual(self.rows(resp), [(q, self.s1, "pending", 0), (a, self.s1, "passed", 0)])       # test navbatga aralashmaydi
        self.assertEqual([c["n"] for c in resp.context["chips"]], [2, 1, 1, 1])
        self.assertEqual(self.rows(self.open(holat="kutmoqda")), [(q, self.s1, "pending", 0)])
        self.assertEqual(self.rows(self.open(holat="baholangan")), [(a, self.s1, "passed", 0)])
        self.assertEqual(self.rows(self.open(holat="testlar")), [(quiz, self.s1, "failed", 0)])           # kirish testi ham yo'q
        grade_quiz(self.quiz, self.s1, FakePost(answers(self.quiz_items, [True, True])), timezone.now())
        self.assertEqual(self.rows(self.open(holat="testlar")), [(quiz, self.s1, "passed", 0)])           # eng yaxshi urinish
        self.assertEqual(self.rows(self.open(holat="testlar", q="s2")), [])
        self.assertEqual(len(self.rows(self.open(q="s1 t"))), 2)
        self.assertContains(self.open(q="yoq"), "Bunday talaba topilmadi")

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
            chat.send_message(work_room(self.course, s), s, "Salom")
        with CaptureQueriesContext(connection) as after:
            self.open()
        self.assertLessEqual(len(after), len(before) + 1)


class DeskWorkTests(DeskBase):
    def test_open_answer_shows_question_grade_form_and_chat(self):
        self.answer(self.s1, "Takrorlash degani")
        resp = self.open(ish=self.key(self.question), talaba=self.s1.pk)
        for text in ("Sikl nima?", "Takrorlash degani", "data-star-form", "data-chat "):
            self.assertContains(resp, text)
        self.assertEqual(resp.context["section"]["key"], "navbat")
        grade_quiz(self.quiz, self.s1, FakePost(answers(self.quiz_items, [True, False])), timezone.now())
        resp = self.open(ish=self.key(self.quiz), talaba=self.s1.pk)
        self.assertEqual((resp.context["section"]["key"], resp.context["status"]), ("navbat", "testlar"))
        self.assertNotIn("holat", resp.context["next_url"])                       # testdan keyin navbatdagi ishga o'tiladi
        self.assertNotContains(resp, "data-star-form")

    def test_work_parts_order(self):
        """Topshiriq, natija, talaba javobi, chat, oxirida baho."""
        self.answer(self.s1, "Takrorlash degani")
        self.login(self.teacher)
        self.grade("question", self.question, self.s1, 4)
        page = self.open(ish=self.key(self.question), talaba=self.s1.pk).content.decode()
        page = page[page.index("data-review"):]
        places = [page.index(x) for x in ("Sikl nima?", "data-result", f"/{self.question.max_score}</strong>", "Takrorlash degani", "data-chat ", "data-star-form")]
        self.assertEqual(places, sorted(places))

    def test_opening_marks_chat_read(self):
        chat.send_message(chat.item_room("question", self.question, self.s1), self.s1, "Takrorlash")
        self.assertEqual(self.nav(self.open())["savollar"], (0, 1))
        self.assertEqual(self.nav(self.open(ish=self.key(self.question), talaba=self.s1.pk))["savollar"], (0, 0))

    def test_final_and_module_work_graded_here_with_own_chat(self):
        for item in (self.ctx.a1, self.ctx.final):
            sub = Submission.objects.create(assignment=item, student=self.s1, method="github")
            resp = self.open(ish=self.key(item), talaba=self.s1.pk)
            self.assertEqual(resp.context["room"], chat.item_room("assignment", item, self.s1))
            self.assertEqual(self.grade("assignment", item, self.s1, 5).status_code, 200)
            sub.refresh_from_db()
            self.assertEqual((sub.status, sub.total_score), ("graded", 100))
        self.login(self.s1)                                                      # talabaga chat topshiriqning o'z sahifasida chiqadi
        self.assertEqual(self.client.get(self.url("task_chat", "assignment", self.ctx.final)).status_code, 404)

    def test_question_opens_beside_the_work(self):
        room = work_room(self.course, self.s1)
        chat.send_message(room, self.s1, "Dars qachon?")
        self.assertEqual([(r["student"], r["unread"]) for r in self.open(b="savollar").context["rows"]], [(self.s1, 1)])
        resp = self.open(b="savollar", ish=self.key(self.ctx.final), talaba=self.s1.pk)
        self.assertContains(resp, f'data-room="{room.pk}"')
        self.assertEqual((resp.context["section"]["key"], resp.context["section"]["unread"]), ("savollar", 0))

    def test_next_goes_forward_and_returns_to_skipped(self):
        for s in (self.s1, self.s2):
            self.answer(s)
        self.submit(self.s1)
        q, a = self.key(self.question), self.key(self.assignment)

        def after(key, student):
            url = self.open(b="navbat", ish=key, talaba=student.pk).context["next_url"]
            return url.split("ish=")[1]
        self.assertEqual(after(q, self.s1), f"{q}&talaba={self.s2.pk}")
        self.assertEqual(after(q, self.s2), f"{a}&talaba={self.s1.pk}")
        self.assertEqual(after(a, self.s1), f"{q}&talaba={self.s1.pk}")

    def test_next_leads_to_waiting_work(self):
        self.answer(self.s1)
        self.submit(self.s2)
        section = "savollar"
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
        chat.send_message(work_room(self.course, self.s2), self.s2, "Salom")
        self.course.chat_responders.set([self.teacher2])
        resp = self.open(self.teacher2)
        self.assertEqual((self.nav(resp)["navbat"], self.nav(resp)["savollar"]), ((0, 0), (0, 1)))
        self.assertNotContains(self.open(self.teacher2, ish=self.key(self.question), talaba=self.s1.pk), "Maxfiy javob")
        self.assertNotIn("savollar", self.nav(self.open()))                       # o'qituvchi baholaydi, chatga kirmaydi
        self.assertEqual(self.client.get(reverse("community:chat_room", args=[work_room(self.course, self.s2).pk])).status_code, 403)

    def test_admin_queue_ignores_messages_answered_by_teacher(self):
        chat.send_message(work_room(self.course, self.s1), self.s1, "Salom")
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
            chat.send_message(work_room(self.course, s), s, "Salom")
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
        for item in (self.question, self.ctx.final):
            self.assertEqual(self.open(self.teacher2, ish=self.key(item), talaba=self.s2.pk).status_code, 403)
        main = self.nav(self.open())                                               # asosiy o'qituvchi hamma ishni ko'radi, o'z talabalariga javob beradi
        self.assertEqual((main["navbat"], main["savollar"]), ((2, 0), (0, 1)))
        full_course(self.teacher2, slug="ikkinchi")
        self.login(self.teacher2)
        links = self.client.get(reverse("assessments:desk")).context["course_links"]
        self.assertEqual([(x["pending"], x["unread"]) for x in links], [(0, 0), (1, 1), (0, 0)])

    def test_removed_student_leaves_the_queue(self):
        self.answer(self.s1)
        Enrollment.objects.filter(student=self.s1).update(access=Enrollment.Access.BLOCKED)
        self.assertEqual(self.rows(self.open()), [])

    def test_one_queue_for_all_courses(self):
        index = reverse("assessments:desk")
        self.login(self.teacher)
        page = reverse("assessments:desk_course", args=[self.course.slug])
        self.assertRedirects(self.client.get(index + "?b=savollar"), page + "?b=savollar")        # bitta kurs
        full_course(self.teacher2, slug="begona")
        second = full_course(self.teacher, slug="ikkinchi").course
        enroll(second, self.s1)
        other = second.assignments.first()
        self.answer(self.s1)
        Submission.objects.create(assignment=other, student=self.s1, method="github")
        self.submit(self.s2)
        self.answer(self.outsider)                                                # kursga yozilmagan — hisobga kirmaydi
        resp = self.client.get(index)
        q, o, a = self.key(self.question), self.key(other), self.key(self.assignment)
        self.assertEqual([(r["key"], r["course"]) for r in resp.context["rows"]], [(q, self.course), (o, second), (a, self.course)])
        self.assertEqual([(x["title"], x["pending"]) for x in resp.context["course_links"]], [("Barça kurslar", 0), (self.course.title, 2), (second.title, 1)])
        opened = self.client.get(index, {"ish": q, "talaba": self.s1.pk})
        self.assertIn(f"ish={o}", opened.context["next_url"])                      # keyingisi boshqa kursdan
        for ish, who in ((o, self.s1), (a, self.s2)):
            self.assertContains(self.client.get(index, {"ish": ish, "talaba": who.pk}), "data-star-form")
        self.assertEqual(self.client.get(index, {"ish": o, "talaba": self.s2.pk}).status_code, 404)
        self.assertEqual(self.client.get(index, {"ish": f"chat-{second.pk}", "talaba": self.s1.pk}).status_code, 404)      # kurs chati endi yo'q
        # kursning o'zida ishlar tugasa, boshqa kursnikiga o'tadi
        self.assertTrue(self.client.get(reverse("assessments:desk_course", args=[second.slug]), {"ish": o, "talaba": self.s1.pk}).context["next_url"].startswith(index + "?"))
        self.assertContains(self.client.get(reverse("home")), '<div class="stat-num">3</div>')
        self.login(self.admin)
        self.assertEqual(len(self.client.get(index).context["course_links"]), 4)

    def test_closed_course_work_is_not_opened_by_other_teacher(self):
        self.answer(self.s1)
        full_course(self.teacher2, slug="b1")
        full_course(self.teacher2, slug="b2")
        self.login(self.teacher2)
        self.assertEqual(self.client.get(reverse("assessments:desk"), {"ish": self.key(self.question), "talaba": self.s1.pk}).status_code, 403)

    def test_menu_item(self):
        item = NavItem.objects.get(route="assessments:desk")
        self.assertEqual((item.show_student, item.show_teacher, item.show_admin), (False, True, True))
        self.login(self.teacher)
        self.assertContains(self.client.get(self.topic.get_absolute_url()), reverse("assessments:desk_course", args=[self.course.slug]))
        self.assertEqual(ChatRoom.objects.count(), 0)


class DeskCodeTests(DeskBase):
    """Kod va qator izohlari ish oynasining o'zida."""

    def setUp(self):
        super().setUp()
        self.sub = Submission.objects.create(assignment=self.assignment, student=self.s1, method="zip",
                                             zip_file=zip_upload({"main.py": "x = 1\ny = 2\n", "util.py": "z = 3\n"}))
        self.code = reverse("assessments:submission_code", args=[self.sub.pk])

    def test_code_is_on_the_page(self):
        resp = self.open(ish=self.key(self.assignment), talaba=self.s1.pk)
        self.assertEqual((resp.context["path"], [p for p, _ in resp.context["files"]]), ("main.py", ["main.py", "util.py"]))
        self.assertContains(resp, f'data-code="{self.code}"')
        self.assertNotContains(resp, 'name="line_start"')

    def test_file_line_and_comment(self):
        self.login(self.teacher)
        self.assertEqual(self.client.get(self.code, {"path": "util.py"}).context["path"], "util.py")
        self.assertContains(self.client.get(self.code, {"path": "main.py", "line": "2"}), 'name="line_start" value="2"')
        add = reverse("assessments:review_comment_add", args=[self.sub.pk])
        data = {"file_path": "main.py", "line_start": 2, "text": "Nomini aniqroq yozing", "bolak": "1"}
        resp = self.client.post(add, data, follow=True)
        self.assertTemplateNotUsed(resp, "base.html")
        self.assertContains(resp, "Nomini aniqroq yozing")
        self.assertEqual(self.client.post(add, {**data, "line_end": 1}).status_code, 400)
        comment = self.sub.review_comments.get()
        resp = self.client.post(reverse("assessments:review_comment_delete", args=[comment.pk]), {"bolak": "1"}, follow=True)
        self.assertNotContains(resp, "Nomini aniqroq yozing")

    def test_who_sees_code(self):
        for user, code in ((self.s1, 200), (self.s2, 403), (self.teacher2, 403)):
            self.login(user)
            self.assertEqual(self.client.get(self.code, {"line": "1"}).status_code, code)
        self.login(self.s1)
        self.assertNotContains(self.client.get(self.code, {"line": "1"}), "data-code-form")
