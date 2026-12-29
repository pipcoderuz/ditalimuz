"""Telegram xabarlari, muddat eslatmalari, haftalik xulosa va orqada qolayotgan talabalar sahifasi."""
from datetime import datetime, timedelta
from io import StringIO
from unittest.mock import patch

import requests
from django.core.management import CommandError, call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from analytics.behind import behind_groups
from assessments.models import Assignment, Attempt, Submission
from assessments.services import grade_submission
from community import chat, support
from community.models import ChatMessage, Notification
from community.notify import notify, notify_many
from courses.models import Course, Enrollment, Module, StudentGroup, Topic, TopicOpening
from design.texts import get_text
from telegram import api, schedule, worker
from telegram.models import DeadlineReminder, TelegramBot, TelegramCode, TelegramLink, TelegramMessage, WeeklySummary

from .helpers import BaseTest, enroll, mk_assignment, mk_quiz, mk_user, send_answer

ON = override_settings(TELEGRAM_BOT_TOKEN="1:SIR", SITE_URL="https://sayt.uz")


def local(*args):
    return timezone.make_aware(datetime(*args))


class FakeTelegram:
    """api.call o'rnida: yuborilganlarni yig'adi, xohlagan xatoni qaytaradi."""

    def __init__(self):
        self.sent, self.updates, self.error = [], [], None

    def __call__(self, method, params=None, wait=15):
        if self.error:
            raise self.error
        if method == "getMe":
            return {"username": "ditalim_bot"}
        if method == "getUpdates":
            return [u for u in self.updates if u["update_id"] >= params["offset"]]
        self.sent.append(params)
        return {"message_id": len(self.sent)}

    def write(self, text, chat_id=77, kind="private"):
        self.updates.append({"update_id": len(self.updates) + 1, "message": {"text": text, "chat": {"id": chat_id, "type": kind, "username": "ali_tg"}}})
        worker.poll(0)

    @property
    def texts(self):
        return [m["text"] for m in self.sent]


@ON
class TelegramTest(BaseTest):
    def setUp(self):
        self.bot = FakeTelegram()
        for p in (patch("telegram.api.call", self.bot), patch("telegram.worker.time.sleep"),
                  patch("telegram.management.commands.run_telegram.close_old_connections")):      # testning tranzaksiyasi uzilmasin
            p.start()
            self.addCleanup(p.stop)
        self.teacher, self.ali = mk_user("ustoz", "teacher"), mk_user("ali")

    def link(self, user, chat_id=77, **kw):
        return TelegramLink.objects.create(user=user, chat_id=chat_id, **kw)

    def deliver(self):
        TelegramMessage.objects.filter(sent_at=None).update(send_after=timezone.now() - timedelta(seconds=1))
        return worker.deliver()


class LinkTests(TelegramTest):
    def setUp(self):
        super().setUp()
        worker.connect()
        worker.poll(0)
        self.login(self.ali)
        self.url = reverse("telegram:settings")

    def test_student_links_from_the_page(self):
        page = self.client.get(self.url)
        code = TelegramCode.objects.get(user=self.ali).code
        self.assertContains(page, f'href="https://t.me/ditalim_bot?start={code}"')
        self.assertRegex(code, r"^[\w-]{1,64}$")                                          # Telegram faqat shularni qabul qiladi
        self.assertEqual(self.client.get(reverse("telegram:status")).json(), {"linked": False})
        self.bot.write(f"/start {code}")
        self.assertEqual(self.client.get(reverse("telegram:status")).json(), {"linked": True})
        self.assertIn("«ali»", self.bot.texts[0])
        self.assertEqual(TelegramLink.objects.get(user=self.ali).name, "@ali_tg")
        self.assertContains(self.client.get(self.url), "@ali_tg")
        self.bot.write(f"/start {code}", chat_id=99)                                      # kod bir martalik
        self.assertEqual(TelegramLink.objects.get().chat_id, 77)

    def test_old_code_blocked_person_and_groups(self):
        self.client.get(self.url)
        row = TelegramCode.objects.get()
        self.bot.write(f"/start {row.code}", kind="group")
        TelegramCode.objects.update(created_at=timezone.now() - timedelta(hours=2))
        self.bot.write(f"/start {row.code}")
        TelegramCode.objects.update(created_at=timezone.now())
        User.objects.filter(pk=self.ali.pk).update(is_active=False)
        self.bot.write(f"/start {row.code}")
        self.assertFalse(TelegramLink.objects.exists())
        self.assertEqual(len(self.bot.sent), 2)                                           # guruhga javob yozilmaydi

    def test_stop_and_blocking_the_bot(self):
        self.link(self.ali)
        self.bot.write("salom")
        self.assertIn("/stop", self.bot.texts[-1])
        self.bot.write("/stop")
        self.assertFalse(TelegramLink.objects.exists())
        self.link(self.ali)
        self.bot.updates.append({"update_id": 50, "my_chat_member": {"chat": {"id": 77}, "new_chat_member": {"status": "kicked"}}})
        worker.poll(0)
        self.assertFalse(TelegramLink.objects.exists())
        self.assertEqual(TelegramBot.get().offset, 51)

    def test_broken_update_does_not_stop_the_rest(self):
        self.bot.updates += [{"update_id": 1, "message": {"chat": {"type": "private"}}}]
        with self.assertLogs("telegram.worker", "ERROR"):
            self.bot.write("/start")
        self.assertEqual(len(self.bot.sent), 1)
        self.assertIn("Здравствуйте", self.bot.texts[0])                                  # tili noma'lum: ikkala tilda

    def test_choice_of_kinds(self):
        self.link(self.ali)
        page = self.client.get(self.url)
        self.assertEqual([k["key"] for k in page.context["kinds"]], ["grade", "reminder", "chat", "news"])
        self.client.post(self.url, {"tur": ["grade", "chat"]})
        self.assertEqual(TelegramLink.objects.get().muted, ["reminder", "news"])
        notify(self.ali, "yangi dars", "/")
        notify(self.ali, "baho", "/", kind="grade")
        self.assertEqual(TelegramMessage.objects.get().kind, "grade")
        self.client.post(reverse("telegram:disconnect"))
        self.assertFalse(TelegramMessage.objects.exists())

    def test_page_when_the_service_is_down(self):
        TelegramBot.objects.update(seen_at=timezone.now() - timedelta(minutes=10))
        self.assertNotContains(self.client.get(self.url), "t.me/")

    def test_admin_page(self):
        self.assertEqual(self.client.get(reverse("telegram:panel")).status_code, 403)
        self.login(mk_user("boss", "admin"))
        self.assertContains(self.client.get(reverse("telegram:panel")), "@ditalim_bot")
        worker.failed(api.TelegramError(401, "Unauthorized"))
        TelegramBot.objects.update(seen_at=None)
        page = self.client.get(reverse("telegram:panel"))
        self.assertContains(page, "401: Unauthorized")
        self.assertNotContains(page, "SIR")


class OffTests(BaseTest):
    """Token berilmagan server: hech narsa ko'rinmaydi va navbatga yozilmaydi."""

    def test_everything_is_off(self):
        ali = mk_user("ali")
        TelegramLink.objects.create(user=ali, chat_id=7)
        notify(ali, "baho", "/", kind="grade")
        self.assertFalse(TelegramMessage.objects.exists())
        self.login(ali)
        self.assertEqual(self.client.get(reverse("telegram:settings")).status_code, 404)
        for name in ("accounts:profile", "community:notifications"):
            self.assertNotContains(self.client.get(reverse(name)), "telegram")
        out = StringIO()
        call_command("run_telegram", stdout=out)
        self.assertIn("TELEGRAM_BOT_TOKEN", out.getvalue())
        self.login(mk_user("boss", "admin"))
        self.assertContains(self.client.get(reverse("telegram:panel")), "@BotFather")


class DeliveryTests(TelegramTest):
    def setUp(self):
        super().setUp()
        self.link(self.ali)

    def test_grade_reaches_telegram_with_a_button(self):
        course = Course.objects.create(title="Python", slug="py", description="d", teacher=self.teacher)
        enroll(course, self.ali)
        work = Submission.objects.create(assignment=mk_assignment(course, kind="final"), student=self.ali)
        grade_submission(work, self.teacher, [(c, c.max_score, "") for c in work.assignment.criteria.all()], "")
        self.assertEqual(worker.deliver(), 0)
        self.assertEqual(self.bot.sent, [])                                               # saytda turgan bo'lsa, o'zi ko'rib oladi
        self.deliver()
        n = Notification.objects.get(user=self.ali, text__contains="100/100")
        sent = next(m for m in self.bot.sent if m["text"] == n.text)
        button = sent["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual((sent["chat_id"], button["url"]), (77, f"https://sayt.uz/bildirishnomalar/{n.pk}/"))

    def test_read_on_the_site_is_not_sent(self):
        notify(self.ali, "a", "/")
        Notification.objects.update(is_read=True)
        self.deliver()
        self.assertEqual((self.bot.sent, TelegramMessage.objects.count()), ([], 0))

    def test_teacher_hears_about_works_in_own_language(self):
        User.objects.filter(pk=self.teacher.pk).update(language="ru")
        self.teacher.refresh_from_db()
        self.link(self.teacher, 88)
        course = Course.objects.create(title="Python", slug="py", description="d", teacher=self.teacher)
        enroll(course, self.ali)
        send_answer(mk_assignment(course, kind="topic", topic=Topic.objects.create(module=Module.objects.create(course=course, title="M"), title="T")), self.ali, "javob")
        self.assertEqual(TelegramMessage.objects.get(link__user=self.teacher).kind, "work")
        self.deliver()
        sent = next(m for m in self.bot.sent if m["chat_id"] == 88)
        self.assertIn("отправлена работа", sent["text"])
        self.assertEqual(sent["reply_markup"]["inline_keyboard"][0][0]["text"], "Открыть на сайте")

    def test_errors(self):
        notify(self.ali, "a", "/")
        for error, attempts in ((api.TelegramError(0, "aloqa yo'q"), 0), (api.TelegramError(502), 0), (api.TelegramError(400, "Bad Request"), 1)):
            self.bot.error = error
            with self.assertLogs("telegram.worker", "WARNING"):
                self.assertEqual(self.deliver(), 0)
            m = TelegramMessage.objects.get()
            self.assertEqual((m.attempts, m.sent_at, m.send_after > timezone.now()), (attempts, None, True))
        self.bot.error = api.TelegramError(429, "Too Many Requests", retry_after=7)
        self.assertEqual(self.deliver(), 7)
        self.bot.error = api.TelegramError(403, "Forbidden: bot was blocked by the user")
        self.deliver()
        self.assertFalse(TelegramLink.objects.exists())

    def test_old_messages_are_dropped(self):
        notify(self.ali, "a", "/")
        TelegramMessage.objects.update(created_at=timezone.now() - timedelta(hours=25))
        self.deliver()
        self.assertEqual((self.bot.sent, TelegramMessage.objects.count()), ([], 0))

    def test_one_message_per_second_to_one_person(self):
        self.link(self.teacher, 88)
        notify(self.ali, "a", "/")
        notify_many([self.ali, self.teacher], "b", "/")
        self.deliver()
        self.assertEqual([m["chat_id"] for m in self.bot.sent], [77, 88])
        with patch("telegram.worker.time.monotonic", side_effect=range(100, 200, 5)):
            self.deliver()
        self.assertEqual(len(self.bot.sent), 3)

    @override_settings(SITE_URL="http://localhost:8000")
    def test_no_button_without_a_public_address(self):
        notify(self.ali, "a", "/")
        self.deliver()
        self.assertNotIn("reply_markup", self.bot.sent[0])

    def test_token_never_leaks_into_errors(self):
        patch.stopall()
        with patch("telegram.api.requests.post", side_effect=requests.ConnectionError("https://api.telegram.org/bot1:SIR/getMe")):
            with self.assertRaises(api.TelegramError) as caught:
                api.call("getMe")
        self.assertNotIn("SIR", str(caught.exception))

    def test_service_runs_once(self):
        call_command("run_telegram", "--once", stdout=StringIO())
        self.assertTrue(TelegramBot.get().is_running)
        self.bot.error = api.TelegramError(401, "Unauthorized")
        with self.assertRaises(CommandError):
            call_command("run_telegram", "--once", stdout=StringIO())
        self.assertIn("Unauthorized", TelegramBot.get().error)


class ChatTests(TelegramTest):
    def setUp(self):
        super().setUp()
        self.link(self.ali)
        self.course = Course.objects.create(title="Python", slug="py", description="d", teacher=self.teacher)
        enroll(self.course, self.ali)
        self.room = chat.course_room(self.course, self.ali)

    def test_talk_is_one_message_and_then_waits(self):
        chat.send_message(self.room, self.teacher, "birinchi")
        chat.send_message(self.room, self.teacher, "ikkinchi")
        self.deliver()
        self.assertEqual(len(self.bot.sent), 1)
        self.assertIn("ikkinchi", self.bot.texts[0])
        chat.send_message(self.room, self.teacher, "uchinchi")
        self.assertGreater(TelegramMessage.objects.get(sent_at=None).send_after, timezone.now() + timedelta(minutes=9))

    def test_read_talk_is_not_sent(self):
        chat.send_message(self.room, self.teacher, "salom")
        chat.mark_read(self.ali, self.room)
        self.deliver()
        self.assertEqual(self.bot.sent, [])

    def test_support_chat_both_ways(self):
        boss = mk_user("boss", "admin")
        self.link(boss, 99)
        room = support.room_for(self.ali)
        chat.send_message(room, self.ali, "savolim bor")
        chat.send_message(room, boss, "eshitaman")                                        # javob yozgan admin savolni o'qigan
        self.deliver()
        self.assertEqual([(m["chat_id"], m["text"]) for m in self.bot.sent], [(77, "💬 Boss Test: eshitaman")])
        self.assertTrue(self.bot.sent[0]["reply_markup"]["inline_keyboard"][0][0]["url"].endswith(reverse("community:support")))


class ReminderTests(TelegramTest):
    def setUp(self):
        super().setUp()
        self.course = Course.objects.create(title="Python", slug="py", description="d", teacher=self.teacher)
        self.module = Module.objects.create(course=self.course, title="M")
        self.topic = Topic.objects.create(module=self.module, title="T")
        enroll(self.course, self.ali)

    def reminded(self):
        return list(Notification.objects.filter(text__contains="⏰").order_by("pk").values_list("user__username", flat=True))

    def test_time_of_the_reminder(self):
        for due, start, expected in (
                (local(2026, 6, 10, 15), None, local(2026, 6, 9, 15)),
                (local(2026, 6, 10, 23, 59), None, local(2026, 6, 9, 20)),                # kechasi emas, shu kuni kechqurun
                (local(2026, 6, 10, 7), None, local(2026, 6, 8, 20)),
                (local(2026, 6, 10, 22), local(2026, 6, 9, 22), local(2026, 6, 10, 10)),  # bir kunlik muddatning yarmida
                (local(2026, 6, 10, 15), local(2026, 6, 1, 15), local(2026, 6, 9, 15))):
            self.assertEqual(schedule.remind_at(due, start), expected, due)

    def relative(self, days=10):
        a = mk_assignment(self.course, kind="topic", topic=self.topic, due_amount=days)
        Assignment.objects.filter(pk=a.pk).update(created_at=local(2026, 1, 1, 12))
        return Assignment.objects.get(pk=a.pk)

    def test_deadline_counted_from_opening(self):
        a = self.relative()
        vali = mk_user("vali")
        enroll(self.course, vali)
        TopicOpening.objects.create(student=self.ali, topic=self.topic, opened_at=local(2026, 6, 1, 15))
        TopicOpening.objects.create(student=vali, topic=self.topic, opened_at=local(2026, 6, 5, 15))
        schedule.run(local(2026, 6, 10, 14))
        self.assertEqual(self.reminded(), [])
        schedule.run(local(2026, 6, 10, 15, 5))
        schedule.run(local(2026, 6, 10, 15, 10))
        self.assertEqual(self.reminded(), ["ali"])
        n = Notification.objects.get(text__contains="⏰")
        self.assertIn("11.06.2026 15:00", n.text)
        self.assertTrue(n.url.endswith(f"#topshiriq-assignment-{a.pk}"))
        self.assertEqual(a.due_at(self.ali), DeadlineReminder.objects.get().due_at)

    def test_who_is_not_reminded(self):
        a = self.relative()
        people = {name: mk_user(name) for name in ("topshirgan", "yiqilgan", "bloklangan", "nofaol")}
        for user in people.values():
            enroll(self.course, user)
        for user in (self.ali, *people.values()):
            TopicOpening.objects.create(student=user, topic=self.topic, opened_at=local(2026, 6, 1, 15))
        Submission.objects.create(assignment=a, student=people["topshirgan"])
        Submission.objects.create(assignment=a, student=people["yiqilgan"], status="graded", passed=False)
        Enrollment.objects.filter(student=people["bloklangan"]).update(access="blocked")
        User.objects.filter(username="nofaol").update(is_active=False)
        schedule.run(local(2026, 6, 10, 22))                                              # kechasi
        self.assertEqual(self.reminded(), [])
        schedule.run(local(2026, 6, 11, 10))
        self.assertEqual(sorted(self.reminded()), ["ali", "yiqilgan"])
        self.assertEqual(DeadlineReminder.objects.count(), 2)

    def test_fixed_date_and_changed_date(self):
        a = mk_assignment(self.course, self.module)
        self.course.quizzes.all().delete()
        today = timezone.localdate()
        noon = timezone.make_aware(datetime.combine(today, datetime.min.time())) + timedelta(hours=12)
        Assignment.objects.filter(pk=a.pk).update(due_date=today)
        schedule.run(noon)
        self.assertEqual(self.reminded(), [])                                             # modul mavzulari tugamagan: topshiriq yopiq
        from courses.models import TopicProgress
        TopicProgress.objects.create(student=self.ali, topic=self.topic)
        schedule.run(noon)
        self.assertEqual(self.reminded(), ["ali"])
        Assignment.objects.filter(pk=a.pk).update(due_date=today + timedelta(days=3))
        schedule.run(noon)
        self.assertEqual(self.reminded(), ["ali"])
        schedule.run(noon + timedelta(days=3))
        self.assertEqual(self.reminded(), ["ali", "ali"])

    def test_draft_course_is_silent(self):
        self.relative()
        TopicOpening.objects.create(student=self.ali, topic=self.topic, opened_at=local(2026, 6, 1, 15))
        Course.objects.update(is_published=False)
        schedule.run(local(2026, 6, 11, 10))
        self.assertEqual(self.reminded(), [])


class BehindTests(TelegramTest):
    def setUp(self):
        super().setUp()
        self.course = Course.objects.create(title="Python", slug="py", description="d", teacher=self.teacher)
        self.topic = Topic.objects.create(module=Module.objects.create(course=self.course, title="M"), title="T")
        self.quiz, _ = mk_quiz(self.course, None, "final")
        self.now = timezone.now()
        self.e = {name: self.student(name, **kw) for name, kw in {
            "ketgan": {"active": 12}, "boshlamagan": {"enrolled": 9}, "yiqilgan": {"active": 0}, "faol": {"active": 1}, "yangi": {}}.items()}
        for score in (20, 40):
            Attempt.objects.create(quiz=self.quiz, student=self.e["yiqilgan"].student, score=score, percent=score, passed=False, started_at=self.now)

    def student(self, name, active=None, enrolled=30, **kw):
        e = enroll(self.course, mk_user(name))
        if name == "yangi":
            enrolled = 1
        Enrollment.objects.filter(pk=e.pk).update(
            enrolled_at=self.now - timedelta(days=enrolled), started_at=None if active is None else self.now - timedelta(days=20),
            last_activity_at=None if active is None else self.now - timedelta(days=active))
        return e

    def names(self, user=None):
        return [r["student"].username for g in behind_groups(user or self.teacher) for r in g["rows"]]

    def test_who_is_behind(self):
        self.assertEqual(self.names(), ["ketgan", "boshlamagan", "yiqilgan"])
        self.login(self.teacher)
        page = self.client.get(reverse("analytics:behind"))
        for text in ("12 kundan beri", "9 kun böldi", "2 marta öta olmagan, eng yaxşi bali 40"):
            self.assertContains(page, text)
        Attempt.objects.create(quiz=self.quiz, student=self.e["yiqilgan"].student, score=90, percent=90, passed=True, started_at=self.now)
        self.assertEqual(self.names(), ["ketgan", "boshlamagan"])
        Course.objects.update(is_published=False)
        self.assertEqual(self.names(), [])
        self.assertContains(self.client.get(reverse("analytics:behind")), get_text("behind.nobody"))

    def test_waiting_for_the_teacher_is_not_behind(self):
        from courses.models import TopicProgress
        self.quiz.delete()
        who = self.e["ketgan"].student
        TopicProgress.objects.create(student=who, topic=self.topic)
        Submission.objects.create(assignment=mk_assignment(self.course, kind="final"), student=who)
        self.assertNotIn("ketgan", self.names())

    def test_message_to_chosen_students(self):
        self.login(self.teacher)
        url = reverse("analytics:behind_message")
        stranger = enroll(Course.objects.create(title="Begona", slug="b", description="d", teacher=mk_user("t2", "teacher")), mk_user("begona"))
        self.client.post(url, {"matn": "Yordam kerakmi?", "talaba": [self.e["ketgan"].pk, self.e["boshlamagan"].pk, stranger.pk, "x"]})
        self.assertEqual(sorted(ChatMessage.objects.values_list("room__student__username", "body")), [("boshlamagan", "Yordam kerakmi?"), ("ketgan", "Yordam kerakmi?")])
        for data in ({"matn": "a"}, {"talaba": self.e["ketgan"].pk}, {"matn": "a" * 2001, "talaba": self.e["ketgan"].pk}):
            self.client.post(url, data)
        self.assertEqual(ChatMessage.objects.count(), 2)

    def test_message_needs_the_right_to_answer(self):
        self.course.chat_responders.add(mk_user("javobgar", "teacher"))
        self.login(self.teacher)
        page = self.client.get(reverse("analytics:behind"))
        self.assertContains(page, "ketgan")
        self.assertNotContains(page, 'name="talaba"')
        self.client.post(reverse("analytics:behind_message"), {"matn": "a", "talaba": self.e["ketgan"].pk})
        self.assertFalse(ChatMessage.objects.exists())

    def test_students_cannot_open(self):
        self.login(self.ali)
        self.assertEqual(self.client.get(reverse("analytics:behind")).status_code, 403)
        self.assertEqual(self.client.post(reverse("analytics:behind_message"), {"matn": "a", "talaba": 1}).status_code, 403)

    def test_divided_groups(self):
        helper = mk_user("yordamchi", "teacher")
        self.course.co_teachers.add(helper)
        Course.objects.update(groups_divided=True)
        group = StudentGroup.objects.create(course=self.course, name="A")
        group.teachers.add(helper)
        Enrollment.objects.filter(pk=self.e["ketgan"].pk).update(group=group)
        self.assertEqual(self.names(helper), ["ketgan"])

    def monday(self):
        today = timezone.localdate()
        day = today - timedelta(days=today.weekday())
        return timezone.make_aware(datetime.combine(day, datetime.min.time())) + timedelta(hours=10)

    def test_weekly_summary(self):
        self.link(self.teacher, 88)
        mk_user("darssiz", "teacher")
        boss = mk_user("boss", "admin")
        monday = self.monday()
        schedule.send_summaries(monday + timedelta(days=3))                               # payshanba
        self.assertFalse(WeeklySummary.objects.exists())
        schedule.send_summaries(monday)
        schedule.send_summaries(monday + timedelta(days=1))
        self.assertEqual(list(WeeklySummary.objects.values_list("teacher__username", flat=True)), ["ustoz"])
        n = Notification.objects.get(user=self.teacher)
        self.assertEqual((n.text, n.url), ("Haftalik xulosa: 3 ta talaba orqada qolyapti.", reverse("analytics:behind")))
        self.assertFalse(Notification.objects.filter(user=boss).exists())
        self.deliver()
        text = self.bot.texts[0]
        for part in ("📋", "«Python»", "• Ketgan Test: 12 kundan beri", "• Yiqilgan Test:"):
            self.assertIn(part, text)

    def test_long_summary_is_cut(self):
        with patch("telegram.schedule.SUMMARY_LINES", 2):
            text = schedule.summary_text(self.teacher, behind_groups(self.teacher))
        self.assertEqual(text.count("•"), 2)
        self.assertIn("Yana 1 ta talaba", text)

    def test_nobody_behind_means_no_message(self):
        Enrollment.objects.all().delete()
        schedule.send_summaries(self.monday())
        self.assertEqual((WeeklySummary.objects.count(), Notification.objects.count()), (1, 0))
