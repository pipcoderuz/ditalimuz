"""Saytda yurish: sahifa yo'li, «Orqaga», menyuda ochiq bo'lim, kurs bo'limlari va talabaning «Bugungi ishlar»i."""
import re
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.urls import URLPattern, get_resolver, reverse
from django.utils import timezone

from assessments.models import Assignment, OpenAnswer, OpenQuestion, Submission
from courses.models import Module, Topic, TopicOpening, TopicProgress
from design.trail import FORMS, PAGES

from .helpers import BaseTest, answers, enroll, full_course, mk_quiz, mk_user, open_forum, pass_pretest, take

# Yo'l chiqmaydigan manzillar: bosh sahifa, kirish oynalari, amal bajaradigan (POST), fayl, yo'naltiruvchi va bo'lak qaytaradigan manzillar
NO_TRAIL = {
    "home", "accounts:login", "accounts:logout", "accounts:register", "accounts:password_reset", "accounts:password_reset_done",
    "accounts:password_reset_confirm", "accounts:chat_routing_update", "accounts:upload_image", "accounts:user_action",
    "analytics:overview_csv", "analytics:course_csv", "analytics:growth", "analytics:growth_student",
    "assessments:question_import_sample", "assessments:question_delete",
    "courses:topic_publish", "courses:topics_publish", "courses:trash_restore", "courses:task_extend",
    "assessments:code_check_all", "assessments:code_check_again", "assessments:code_grade_accept", "assessments:submission_code",
    "assessments:review_comment_add", "assessments:review_comment_delete", "assessments:answer_submit",
    "assessments:answer_file", "assessments:open_answer_grade", "assessments:plagiarism_open", "assessments:plagiarism_update",
    "community:thread_delete", "community:post_delete", "community:notifications_read_all", "community:notification_open",
    "community:support_settings", "community:support_action", "community:start_chat", "community:open_room", "community:course_chat",
    "community:chat_file", "community:chat_history", "community:chat_send", "courses:topic_complete",
    "courses:join", "courses:roster_sample", "courses:invite_only", "courses:invite_action", "courses:announcement_delete",
    "courses:task_chat", "courses:task_review",
    "courses:task_grade", "courses:competency_delete", "courses:learn", "courses:structure_order", "courses:module_quick", "courses:topic_quick",
    "courses:course_publish", "courses:course_preview", "assessments:comment_save", "assessments:comment_delete", "courses:course_duplicate", "courses:students_group", "courses:students_restore", "courses:group_delete",
    "courses:enroll", "design:set_language", "design:course_field_order", "design:course_field_remove", "design:course_field_restore",
    "design:course_field_delete", "design:block_action", "gamification:achievements_switch", "gamification:achievements_standard",
    "gamification:achievement_delete", "telegram:status", "telegram:disconnect", "analytics:behind_message",
    "robots", "sitemap", "courses:share_picture", "courses:review", "courses:trial_topic",
    "ops:file", "ops:email_confirm", "ops:email_resend", "ops:error_close", "assessments:quiz_save", "assessments:quiz_to_bank",
    "assessments:draw_add", "assessments:draw_delete", "assessments:bank_action", "assessments:practice_check", "assessments:code_try",
    "study:note_save", "privacy:cancel_request", "privacy:request_action",
}


def url_names(patterns, prefix=""):
    for p in patterns:
        if isinstance(p, URLPattern):
            if p.name:
                yield prefix + p.name
        elif p.namespace != "admin":
            yield from url_names(p.url_patterns, f"{p.namespace}:" if p.namespace else prefix)


def open_course():
    """Talabasi yozilgan va kirish testidan o'tgan kurs."""
    ctx = full_course(mk_user("ustoz", "teacher"))
    ctx.teacher, ctx.student = ctx.course.teacher, mk_user("talaba")
    enroll(ctx.course, ctx.student)
    pass_pretest(ctx, ctx.student)
    return ctx


class NavigationTests(BaseTest):
    def setUp(self):
        self.ctx = open_course()
        self.teacher, self.student, self.course = self.ctx.teacher, self.ctx.student, self.ctx.course

    def steps(self, url, **kw):
        resp = self.client.get(url, **kw)
        self.assertEqual(resp.status_code, 200, url)
        bar = re.search(r"<div class=\"crumbs\".*?</nav>", resp.content.decode(), re.S)
        self.assertIsNotNone(bar, url)
        self.bar = bar[0]
        return [re.sub(r"<[^>]+>|🏠", "", li).strip() for li in re.findall(r"<li>(.*?)</li>", self.bar, re.S)]

    def test_every_page_is_registered(self):
        """Yangi sahifa: design/trail.py dagi PAGES ga, sahifa ko'rsatmaydigan manzil shu fayldagi NO_TRAIL ga qo'shiladi."""
        names = {n for n in url_names(get_resolver().url_patterns) if n != "community:"}
        self.assertEqual(names - set(PAGES) - NO_TRAIL, set())
        self.assertEqual(set(PAGES) & NO_TRAIL, set())
        self.assertEqual(FORMS - set(PAGES), set())

    def test_lesson_quiz_and_result(self):
        self.login(self.student)
        quiz, items = mk_quiz(self.course, kind="topic", topic=self.ctx.t1)
        names = self.steps(quiz.get_absolute_url())
        self.assertEqual(names[1:], ["Kurslar", self.course.title, self.ctx.t1.module.title, self.ctx.t1.title, quiz.title])
        self.assertIn(f'href="{self.ctx.t1.get_absolute_url()}" data-back', self.bar)
        resp = take(self.client, quiz, answers(items, [True, True]))
        self.assertEqual(self.steps(resp["Location"])[-2:], [quiz.title, "Natija"])
        self.assertContains(self.client.get(resp["Location"]), f'href="{self.ctx.t1.get_absolute_url()}"><span class="truncate">Davom etiş')

    def test_teacher_pages(self):
        open_forum()
        self.login(self.teacher)
        c, t = self.course, self.ctx.t1
        a = Assignment.objects.create(course=c, topic=t, kind="topic", title="Kalkulyator", description="x")
        q = OpenQuestion.objects.create(course=c, topic=t, text="Nega?")
        quiz, items = mk_quiz(c, kind="final")
        sub = Submission.objects.create(assignment=a, student=self.student)
        for url, tail in [
            (reverse("courses:module_edit", args=[t.module_id]), None), (reverse("courses:topic_create", args=[t.module_id]), None),
            (reverse("courses:topic_edit", args=[t.pk]), [t.title, "Tahrirlaş"]), (reverse("courses:topic_delete", args=[t.pk]), None),
            (reverse("assessments:quiz_create", args=[c.slug]) + f"?tur=topic&mavzu={t.pk}", [t.title, "Test: Yangi"]),
            (reverse("assessments:assignment_create", args=[c.slug]) + f"?tur=module&modul={self.ctx.m2.pk}", ["M2", "Topşiriq: Yangi"]),
            (reverse("assessments:question_create", args=[quiz.pk]), [quiz.title, "Yangi savol"]),
            (reverse("assessments:question_edit", args=[items[0][0].pk]), [quiz.title, "Savolni tahrirlaş"]),
            (reverse("assessments:question_import", args=[quiz.pk]), None), (reverse("assessments:code_check_edit", args=[a.pk]), None),
            (reverse("assessments:open_question_edit", args=[q.pk]), [t.title, "Oçiq savol"]), (reverse("assessments:open_question_answers", args=[q.pk]), None),
            (sub.get_absolute_url(), [a.title, self.student.display_name]), (reverse("assessments:assignment_edit", args=[a.pk]), None),
            (reverse("assessments:desk_course", args=[c.slug]), ["Baholaş", c.title]),
            (reverse("analytics:student_stats", args=[c.slug, self.student.pk]), ["Statistika", self.student.display_name]),
            (reverse("gamification:achievement_create", args=[c.slug]), None), (reverse("community:thread_create"), None),
            (reverse("assessments:plagiarism_settings"), None), (reverse("accounts:password_change"), None),
        ]:
            names = self.steps(url)
            if tail:
                self.assertEqual(names[-len(tail):], tail, url)
        for name in ("structure", "course_edit", "students", "groups", "competencies"):
            self.assertEqual(self.steps(reverse(f"courses:{name}", args=[c.slug]))[2], c.title)

    def test_admin_panel_follows_its_menu(self):
        self.login(mk_user("nav_admin", "admin"))
        self.assertEqual(self.steps(reverse("design:texts"))[1:], ["Boşqaruv", "Yozuvlar"])
        self.assertEqual(self.steps(reverse("accounts:user_edit", args=[self.student.pk]))[1:3], ["Boşqaruv", "Foydalanuvçilar"])
        for name in ("accounts:admin_panel", "accounts:users", "accounts:user_create", "accounts:settings_update", "accounts:chat_routing", "accounts:design_center",
                     "design:course_form", "design:menu", "design:translations", "design:blocks", "community:support", "analytics:overview"):
            self.steps(reverse(name))

    def test_unsaved_name_is_not_shown(self):
        self.login(self.teacher)
        resp = self.client.post(reverse("courses:topic_edit", args=[self.ctx.t1.pk]), {"title": "Saqlanmagan", "video_url": "xato"})
        bar = resp.content.decode().split('class="crumbs"')[1].split("</nav>")[0]
        self.assertIn(self.ctx.t1.title, bar)
        self.assertNotIn("Saqlanmagan", bar)

    def test_closed_page_does_not_tell_its_name(self):
        self.login(mk_user("begona", "teacher"))
        resp = self.client.get(reverse("courses:topic_edit", args=[self.ctx.t1.pk]))
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn(self.ctx.t1.title, resp.content.decode())
        self.assertNotIn("data-trail", resp.content.decode())
        self.assertEqual(self.client.get(reverse("courses:topic_detail", args=[99999])).status_code, 404)

    def test_menu_shows_where_you_are(self):
        self.login(self.student)
        url = re.escape(reverse("courses:course_list"))
        self.assertRegex(self.client.get(self.ctx.t1.get_absolute_url()).content.decode(), rf'<a href="{url}"\s+aria-current="page" class="nav-link"')
        self.assertNotRegex(self.client.get("/").content.decode(), rf'<a href="{url}"\s+aria-current')

    def test_course_tabs_on_all_course_pages(self):
        self.login(self.teacher)
        slug = self.course.slug
        Submission.objects.create(assignment=Assignment.objects.create(course=self.course, kind="final", title="L", description="x"), student=self.student)
        for name, tab_link in [("courses:course_detail", "courses:course_detail"), ("courses:course_edit", "courses:course_detail"),
                               ("analytics:course_analytics", "analytics:course_analytics"), ("courses:competencies", "courses:structure"),
                               ("assessments:bank", "courses:structure"), ("courses:students", "courses:students"), ("courses:groups", "courses:students")]:
            html = self.client.get(reverse(name, args=[slug])).content.decode().split("data-tabs")[1].split("</nav>")[0]
            main = html.split("</form>")[0]
            self.assertEqual(main.count('class="tab"'), 5)
            self.assertRegex(main, f'class="tab" href="{reverse(tab_link, args=[slug])}" aria-current="(true|page)"')
            self.assertIn(f'href="{reverse(name, args=[slug])}" aria-current="page"', html)
            self.assertIn('<span class="badge badge-red">1</span>', html)
            for tab in ("courses:structure", "assessments:desk_course", "courses:students", "analytics:course_analytics"):
                self.assertIn(reverse(tab, args=[slug]), html)
        self.login(self.student)
        self.assertNotContains(self.client.get(reverse("courses:course_detail", args=[slug])), "data-tabs")

    def test_own_pages_do_not_open_new_windows(self):
        for path in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):
            for tag in re.findall(r'<a [^>]*target="_blank"[^>]*>', path.read_text(encoding="utf-8")):
                self.assertNotRegex(tag, r'href="\{% url|get_absolute_url', path.name)

    def test_save_and_add_another_question(self):
        self.login(self.teacher)
        quiz, _ = mk_quiz(self.course, kind="final")
        url = reverse("assessments:question_create", args=[quiz.pk])
        data = {"text": "S", "kind": "single", "points": 1, "code_language": "python", "choices-TOTAL_FORMS": 2, "choices-INITIAL_FORMS": 0,
                "choices-0-text": "a", "choices-0-is_correct": "on", "choices-1-text": "b"}
        self.assertRedirects(self.client.post(url, {**data, "yana": "1"}), url)
        self.assertRedirects(self.client.post(url, data), quiz.get_absolute_url())
        self.assertEqual(quiz.questions.count(), 4)

    def test_last_topic_leads_to_next_module(self):
        self.login(self.student)
        nxt = Module.objects.create(course=self.course, title="Keyingi", order=99)
        topic = Topic.objects.create(module=nxt, title="Yangi modul mavzusi", order=1)
        order = [t for m in self.course.modules.all() for t in m.topics.all()]
        for t in order[:-2]:
            TopicProgress.objects.create(student=self.student, topic=t)
        last = order[-2]
        self.course.quizzes.all().delete()
        self.course.assignments.all().delete()
        self.assertRedirects(self.client.post(reverse("courses:topic_complete", args=[last.pk])), topic.get_absolute_url())
        self.assertEqual(self.client.get(topic.get_absolute_url()).context["prev_topic"], last)
        self.assertEqual(self.client.get(last.get_absolute_url()).context["next_topic"], topic)


class TodayTests(BaseTest):
    def setUp(self):
        self.ctx = open_course()
        self.student, self.course, self.topic = self.ctx.student, self.ctx.course, self.ctx.t1
        self.course.end_date = None
        self.course.save()
        self.course.modules.update(end_date=None)
        self.login(self.student)

    def today(self):
        return self.client.get("/").context["today"]

    def work(self, title, **kw):
        return Assignment.objects.create(course=self.course, topic=self.topic, kind="topic", title=title, description="x", **kw)

    def test_deadlines_in_order(self):
        TopicOpening.objects.create(student=self.student, topic=self.topic)
        day = timezone.localdate()
        self.work("Uzoq", due_date=day + timedelta(days=30))
        self.work("Muddatsiz")
        self.work("Uch kun", due_amount=3)
        self.work("Bugun", due_date=day)
        self.work("Kechikkan", due_date=day - timedelta(days=2))
        self.work("Ertaga", due_date=day + timedelta(days=1))
        rows = self.today()["todo"]
        self.assertEqual([r["title"] for r in rows], ["Kechikkan", "Bugun", "Ertaga", "Uch kun"])
        self.assertEqual([r["when"] for r in rows], ["Muddati ötgan", "Bugun oxirgi kun", "Ertaga oxirgi kun", "3 kun qoldi"])
        self.assertContains(self.client.get("/"), f"#topshiriq-assignment-{rows[0]['url'].rsplit('-', 1)[1]}")

    def test_waiting_passed_and_locked_work_is_left_out(self):
        day = timezone.localdate()
        waiting, passed = self.work("Kutmoqda", due_date=day), self.work("Otdi", due_date=day)
        Submission.objects.create(assignment=waiting, student=self.student)
        Submission.objects.create(assignment=passed, student=self.student, status="graded", total_score=90, passed=True, graded_at=timezone.now())
        locked = Topic.objects.create(module=self.topic.module, title="Yopiq", order=99)
        Assignment.objects.create(course=self.course, topic=locked, kind="topic", title="Yopiq ish", description="x", due_date=day)
        today = self.today()
        self.assertEqual(today["todo"], [])
        self.assertEqual([r["title"] for r in today["grades"]], ["Otdi"])

    def test_redo_and_old_grades(self):
        now = timezone.now()
        failed = self.work("Qayta")
        Submission.objects.create(assignment=failed, student=self.student, status="graded", total_score=30, passed=False, graded_at=now)
        q = OpenQuestion.objects.create(course=self.course, topic=self.topic, text="Nega?")
        OpenAnswer.objects.create(question=q, student=self.student, text="x", status="graded", score=100, passed=True, graded_at=now - timedelta(days=20))
        quiz, items = mk_quiz(self.course, kind="topic", topic=self.topic, max_attempts=2)
        take(self.client, quiz, answers(items, [False, False]))
        today = self.today()
        self.assertEqual({r["title"] for r in today["todo"]}, {"Qayta", quiz.title})
        self.assertEqual(today["grades"], [])
        take(self.client, quiz, answers(items, [False, False]))        # urinishlar tugadi
        self.assertEqual([r["title"] for r in self.today()["todo"]], ["Qayta"])

    def test_other_students_and_closed_course(self):
        self.work("Bugun", due_date=timezone.localdate())
        Submission.objects.create(assignment=self.work("Birovniki"), student=mk_user("boshqa"), status="graded", total_score=1, passed=False, graded_at=timezone.now())
        self.assertEqual([r["title"] for r in self.today()["todo"]], ["Bugun"])
        self.course.enrollments.update(status="completed")
        self.assertEqual(self.today()["todo"], [])
        self.course.enrollments.update(access="blocked")
        self.assertEqual(self.today()["count"], 0)

    def test_numbers_and_names_are_put_into_fixed_texts(self):
        """{% tr %} matnidagi {soni} kabi joylar to'ladi, qiymat esa himoyalanadi."""
        from django.template import engines
        page = engines["django"].from_string('{% load design_tags %}{% tr "{soni} ta foydalanuvchi" soni=n %}')
        self.assertEqual(page.render({"n": 29}), "29 ta foydalanuvçi")
        self.assertNotIn("<b>", page.render({"n": "<b>"}))
