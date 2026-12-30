"""Bo'limlar birga: bo'lingan guruhlarda plagiat, avtomatik baho va yutuqlar, baholash bo'limi va statistikada ko'rinishi."""
from datetime import timedelta

from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlatformSettings
from analytics.behind import FAILED_TIMES, course_behind
from analytics.course_stats import student_rows
from assessments import display, plagiarism, regrade
from assessments.answers import submit as submit_answer
from assessments.models import Assignment, Attempt, CodeCheck, CodeRun, CodeTest, GradeChange, PlagiarismFlag, Question, Quiz, QuizSession, Submission
from assessments.services import process_submission
from assessments.sessions import close_expired
from community import chat, support
from community.models import Notification
from courses import readiness, trash
from courses.models import Course, CourseInvite, Enrollment, Topic, TopicFile
from courses.services import grading_url
from gamification.models import Achievement, UserBadge
from gamification.services import check_course
from privacy.deletion import delete_account
from study.models import LessonNote
from study.search import search

from .helpers import BaseTest, begin, enroll, full_course, mk_quiz, mk_user, pass_pretest, zip_upload
from .test_assessments import CODE_A
from .test_code_checks import CODE, CodeBase
from .test_groups import GroupBase
from .test_security import TempMedia


def submit(assignment, student, code):
    sub = Submission.objects.create(assignment=assignment, student=student, zip_file=zip_upload({"main.py": code}))
    process_submission(sub)
    return sub


class PlagiarismInGroupsTests(GroupBase):
    """s1 — co ning, s2 — co2 ning guruhida, s3 — guruhsiz (asosiy o'qituvchida)."""

    def setUp(self):
        super().setUp()
        self.divide()
        self.assignment.check_plagiarism = True
        self.assignment.save()
        for s in (self.s2, self.s3, self.s1):
            submit(self.assignment, s, CODE_A)

    def pair(self, a, b):
        return reverse("assessments:plagiarism_pair", args=["topshiriq", self.assignment.pk, a.pk, b.pk])

    def test_teacher_sees_pairs_of_own_students(self):
        self.assertEqual(PlagiarismFlag.objects.count(), 3)
        for user, n in ((self.main, 3), (self.admin, 3), (self.co, 2), (self.co2, 2), (self.stranger, 0)):
            self.assertEqual(plagiarism.flags_for(user).count(), n, user)
        self.login(self.co)
        self.assertEqual(self.client.get(self.pair(self.s1, self.s2)).status_code, 200)
        self.assertEqual(self.client.get(self.pair(self.s2, self.s3)).status_code, 403)
        self.login(self.stranger)
        self.assertEqual(self.client.get(self.pair(self.s1, self.s2)).status_code, 403)

    def test_links_open_own_work_only(self):
        self.login(self.co)
        sides = {s["student"]: s["url"] for s in self.client.get(self.pair(self.s1, self.s2)).context["sides"]}
        self.assertEqual(sides, {self.s1: grading_url(self.course, f"assignment-{self.assignment.pk}", self.s1.pk), self.s2: ""})
        self.assertEqual(self.client.get(sides[self.s1]).status_code, 200)

    def test_group_page_is_based_on_own_student(self):
        self.login(self.co)
        flag = plagiarism.flags_for(self.co).first()
        for query in ("", f"?asos={self.s2.pk}"):
            page = self.client.get(reverse("assessments:plagiarism_group", args=[flag.pk]) + query)
            self.assertEqual([w.student for w in page.context["choices"]], [self.s1])
            self.assertEqual(page.context["base"].student, self.s1)
            self.assertEqual({o["student"] for o in page.context["others"]}, {self.s2, self.s3})
            for other in page.context["others"]:
                self.assertEqual(self.client.get(other["url"]).status_code, 200)

    def test_group_decision_leaves_other_teachers_pairs(self):
        self.login(self.co)
        flag = plagiarism.flags_for(self.co).first()
        self.client.post(reverse("assessments:plagiarism_update", args=[flag.pk]), {"status": "dismissed", "hammasi": "1"})
        left = PlagiarismFlag.objects.get(status="open")
        self.assertEqual({w.student for w in left.works}, {self.s2, self.s3})
        self.assertEqual(self.client.post(reverse("assessments:plagiarism_update", args=[left.pk]), {"status": "dismissed"}).status_code, 403)

    def test_warning_goes_to_the_group_teacher(self):
        link = reverse("assessments:plagiarism_open", args=[1])[:-2]
        got = Notification.objects.filter(url__startswith=link.rsplit("/", 1)[0])
        self.assertTrue(got.filter(user=self.co).exists())           # oxirgi yuborgan s1 — co ning talabasi
        self.assertFalse(got.filter(user=self.co2).exists())
        self.login(self.co)
        self.assertEqual(self.client.get(got.get(user=self.co).url, follow=True).status_code, 200)

    def test_co_teacher_chooses_items(self):
        self.login(self.co)
        page = self.client.get(reverse("assessments:plagiarism_settings"))
        self.assertEqual(page.context["course"], self.course)

    def test_warning_is_shown_in_the_grading_desk(self):
        self.login(self.co)
        page = self.client.get(grading_url(self.course, f"assignment-{self.assignment.pk}", self.s1.pk))
        self.assertContains(page, self.pair(self.s1, self.s2))


class AutoGradeInGroupsTests(CodeBase):
    def setUp(self):
        super().setUp()
        self.course = self.ctx.course
        self.co, self.co2, self.other = mk_user("co", "teacher"), mk_user("co2", "teacher"), mk_user("s2")
        self.course.co_teachers.set([self.co, self.co2])
        self.course.groups_divided = True
        self.course.save()
        for teacher, student, name in ((self.co, self.student, "A"), (self.co2, self.other, "B")):
            group = self.course.groups.create(name=name)
            group.teachers.set([teacher])
            Enrollment.objects.update_or_create(course=self.course, student=student, defaults={"group": group})

    def test_only_group_teacher_accepts_and_checks_again(self):
        CodeCheck.objects.update(auto_publish=False)
        sub = self.submit()
        self.work()
        score = str(self.score(sub))
        self.login(self.co2)
        for name in ("code_grade_accept", "code_check_again"):
            self.assertEqual(self.client.post(reverse(f"assessments:{name}", args=[sub.pk]), {"score": score}).status_code, 403)
        desk = grading_url(self.course, f"assignment-{self.a.pk}", self.student.pk)
        self.login(self.co)
        page = self.client.get(desk)
        self.assertEqual(page.context["suggested"], int(score))
        self.assertContains(page, reverse("assessments:code_grade_accept", args=[sub.pk]))
        self.assertRedirects(self.client.post(reverse("assessments:code_grade_accept", args=[sub.pk]), {"score": score, "desk": "1"}), desk)
        sub.refresh_from_db()
        self.assertEqual((sub.status, sub.graded_by), ("graded", self.co))

    def score(self, sub):
        from assessments.autocheck import suggested_score

        return suggested_score(sub, CodeRun.objects.get(submission=sub).percent)

    def test_check_all_takes_own_students(self):
        subs = [self.submit(), submit(self.a, self.other, CODE)]
        self.work()
        self.login(self.co)
        self.client.post(reverse("assessments:code_check_all", args=[self.a.pk]))
        self.assertEqual([CodeRun.objects.get(submission=s).status for s in subs], ["queued", "done"])

    def test_automatic_grade_reaches_achievements_statistics_and_desk(self):
        CodeTest.objects.filter(expected="maxfiy-javob").update(expected="14")
        item = Achievement.objects.create(course=self.course, code="kod", icon="🚀", title="Kod ustasi", rule="work_score", value=100, assignment=self.a)
        self.submit()
        self.work()
        self.assertTrue(UserBadge.objects.filter(user=self.student, achievement=item).exists())
        row = next(r for r in student_rows(self.course) if r["student"] == self.student)
        self.assertEqual(row["scores"][f"assignment-{self.a.pk}"], 100)
        self.login(self.co)
        self.assertContains(self.client.get(reverse("analytics:student_stats", args=[self.course.slug, self.student.pk])), "Kod ustasi")
        page = self.client.get(grading_url(self.course, f"assignment-{self.a.pk}", self.student.pk))
        self.assertEqual(page.context["result"]["score"], 100)
        self.assertTrue(page.context["auto"]["automatic"])
        self.assertNotIn("suggested", page.context)


class ClosedStudentAchievementTests(GroupBase):
    def test_removed_student_gets_it_after_return(self):
        submit(self.assignment, self.s1, CODE_A)
        self.close(self.s1, kind="blocked")
        item = Achievement.objects.create(course=self.course, code="erta", icon="⏰", title="Erta", rule="early", value=1)
        self.assertEqual(check_course(self.course), 0)
        self.client.post(self.url("students_restore"), {"bitta": self.s1.pk})
        self.assertTrue(UserBadge.objects.filter(user=self.s1, achievement=item).exists())


class AnswersQuestionsAndSupportTests(GroupBase):
    """Javob, savol va adminlarga xabar uch xil joyga tushadi: navbat, «Savollar» va «Biz bilan aloqa»."""

    def rows(self, section):
        page = self.client.get(reverse("assessments:desk_course", args=[self.course.slug]) + f"?b={section}")
        return [(r["key"], r["student"]) for r in page.context["rows"]]

    def bells(self, user):
        return Notification.objects.filter(user=user, is_read=False, text__startswith="💬").count()

    def test_each_goes_to_its_own_place(self):
        self.divide()
        key = f"assignment-{self.assignment.pk}"
        submit_answer("assignment", self.assignment, self.s1, "<p>Mening javobim</p>")
        room = chat.item_room("assignment", self.assignment, self.s1)
        chat.send_message(room, self.s1, "Bu shart nimani bildiradi?")
        chat.send_message(support.room_for(self.s1), self.s1, "Parolim ishlamayapti")
        self.assertEqual(Submission.objects.filter(student=self.s1).count(), 1)          # savol baholanadigan ish emas
        self.login(self.co)
        self.assertEqual((self.rows("navbat"), self.rows("savollar")), ([(key, self.s1)], [(key, self.s1)]))
        self.assertEqual((self.bells(self.co), self.bells(self.co2), self.bells(self.admin)), (1, 0, 0))
        self.assertEqual((support.unread_count(self.admin), support.unread_count(self.co)), (1, 0))

        opened = self.client.get(reverse("community:open_room", args=[room.pk]), follow=True)       # qo'ng'iroqchadan baholashga
        self.assertEqual((opened.context["work"].student, opened.context["room"]), (self.s1, room))
        self.assertEqual(self.bells(self.co), 0)

    def test_support_chat_is_not_in_the_grading_desk(self):
        chat.send_message(support.room_for(self.s1), self.s1, "Salom")
        self.login(self.admin)
        self.assertEqual((self.rows("navbat"), self.rows("savollar")), ([], []))


class TrialFilesTests(TempMedia):
    """Sinov darsi fayllari himoyalangan papkada, lekin mehmonga ochiq; qolgan darslarniki yopiq."""

    def test_guest_gets_only_trial_files(self):
        course = full_course(mk_user("t1", "teacher")).course
        trial, other = Topic.objects.filter(module__course=course).order_by("pk")[:2]
        rows = [TopicFile.objects.create(topic=t, name="dars.pdf", file=ContentFile(b"pdf", name=f"{t.pk}.pdf")) for t in (trial, other)]
        trial.video_file.save("dars.mp4", ContentFile(b"video"))
        course.trial_topic = trial
        course.save()
        self.assertIn(rows[0].file.url, self.client.get(trial.get_absolute_url()).content.decode())
        outsider = mk_user("s9")
        for user in (None, outsider):
            if user:
                self.client.force_login(user)
            self.assertEqual(self.client.get(rows[0].file.url).status_code, 200)
            self.assertEqual(self.client.get(trial.video_file.url).status_code, 200)
            self.assertEqual(self.client.get(rows[1].file.url).status_code, 403 if user else 302)
        Course.objects.filter(pk=course.pk).update(is_published=False)
        self.assertEqual(self.client.get(rows[0].file.url).status_code, 403)


class QuizSessionElsewhereTests(BaseTest):
    """Boshlangan test bosh sahifada, orqada qolganlar ro'yxatida va bank sahifalarining yo'lida."""

    def setUp(self):
        super().setUp()
        self.teacher, self.student = mk_user("t1", "teacher"), mk_user("s1")
        data = full_course(self.teacher)
        self.course = data.course
        self.course.quizzes.all().delete()
        self.quiz, self.items = mk_quiz(self.course, kind="topic", topic=data.t1, time_limit_minutes=10)
        enroll(self.course, self.student)

    def expire(self):
        QuizSession.objects.update(started_at=timezone.now() - timedelta(hours=1), ends_at=timezone.now() - timedelta(minutes=50))

    def test_started_quiz_is_in_todo(self):
        self.client.force_login(self.student)
        begin(self.client, self.quiz)
        todo = self.client.get(reverse("home")).context["today"]["todo"]
        self.assertEqual([r["url"] for r in todo if r.get("resume")], [reverse("assessments:quiz_take", args=[self.quiz.pk])])
        self.expire()
        rows = [r for r in self.client.get(reverse("home")).context["today"]["todo"] if r["kind"] == "quiz"]
        self.assertEqual([(bool(r.get("resume")), r["redo"]) for r in rows], [(False, True)])

    def test_expired_attempt_counts_as_failed(self):
        self.client.force_login(self.student)
        for _ in range(FAILED_TIMES):
            begin(self.client, self.quiz)
            self.expire()
            if _ == 0:
                close_expired()
        found = course_behind(self.course, Enrollment.objects.filter(course=self.course))
        self.assertEqual([(r["kind"], r["tries"]) for r in found[0]["reasons"] if r["kind"] == "quiz"], [("quiz", FAILED_TIMES)])

    def test_bank_pages_have_trail_and_tab(self):
        self.client.force_login(self.teacher)
        bank = reverse("assessments:bank", args=[self.course.slug])
        self.assertContains(self.client.get(reverse("courses:structure", args=[self.course.slug])), f'href="{bank}"')
        question = Question.objects.create(bank=self.course, text="Bankdagi savol")
        for url in (reverse("assessments:bank_question_create", args=[self.course.slug]), reverse("assessments:bank_import", args=[self.course.slug]),
                    reverse("assessments:question_edit", args=[question.pk])):
            self.assertContains(self.client.get(url), f'href="{bank}"', msg_prefix=url)


class ProposalsTogetherTests(BaseTest):
    """Qoralama va savat, talaba ko'rinishi, nashrdan oldingi tekshiruv, qidiruv, yopiq kurs va yangi savol turlari birga."""

    def setUp(self):
        self.teacher, self.student = mk_user("ustoz", "teacher"), mk_user("ali")
        self.ctx = full_course(self.teacher)
        self.course = self.ctx.course
        enroll(self.course, self.student)
        pass_pretest(self.ctx, self.student)
        PlatformSettings.get()
        PlatformSettings.objects.update(progressive_learning=False)
        self.draft = Topic.objects.create(module=self.ctx.m1, title="Qoralama dars", content="<p>maxfiy parcha</p>", order=9, publish_at=None, announced=False)
        self.quiz, _ = mk_quiz(self.course, kind="topic", topic=self.draft)

    def as_teacher(self, url, **data):
        self.login(self.teacher)
        return self.client.post(url, data) if data else self.client.get(url)

    def found(self, q):
        return [str(r["title"]) for g in search(self.student, q)[0] for r in g["rows"]]

    def test_student_view_shows_drafts_and_changes_nothing(self):
        Course.objects.filter(pk=self.course.pk).update(is_published=False, invite_only=True)
        CourseInvite.objects.create(course=self.course)
        self.as_teacher(reverse("courses:course_preview", args=[self.course.slug]), holat="boshla")
        before = Notification.objects.count()
        take_url = reverse("assessments:quiz_take", args=[self.quiz.pk])
        for url in (self.course.get_absolute_url(), self.draft.get_absolute_url(), self.quiz.get_absolute_url(), take_url):
            page = self.client.get(url)
            self.assertContains(page, 'data-preview="1"', msg_prefix=url)
            self.assertContains(page, "Hali oçilmagan 1 ta mavzu", msg_prefix=url)
            self.assertNotContains(page, reverse("study:search"), msg_prefix=url)       # talabaning o'z sahifalari o'qituvchiga yopiq
            self.assertNotContains(page, f'href="{reverse("study:notes")}"', msg_prefix=url)
        self.draft.refresh_from_db()
        self.assertEqual((self.draft.publish_at, self.draft.announced, Notification.objects.count()), (None, False, before))
        Course.objects.filter(pk=self.course.pk).update(is_published=True)
        self.login(self.student)
        self.assertNotContains(self.client.get(self.course.get_absolute_url()), "Qoralama dars")
        self.assertNotEqual(self.client.get(self.draft.get_absolute_url()).status_code, 200)

    def test_check_lists_drafts_but_not_their_content(self):
        Quiz.objects.create(course=self.course, topic=self.draft, kind="topic", title="Savolsiz")
        labels = lambda: [r["label"] for g in readiness.gaps(self.course) for r in g["rows"]]
        self.assertEqual(labels(), ["Qoralama dars"])
        self.assertEqual(self.as_teacher(reverse("courses:structure", args=[self.course.slug])).context["gap_count"], 0)       # u yerda alohida aytiladi
        self.assertEqual(self.as_teacher(reverse("courses:course_check", args=[self.course.slug])).status_code, 200)
        Topic.objects.filter(pk=self.draft.pk).update(publish_at=timezone.now() + timedelta(days=1))       # o'zi ochiladi: ichi tekshiriladi
        self.assertEqual(labels(), ["Savolsiz"])
        trash.move(self.draft, self.teacher)
        self.assertEqual(labels(), [])

    def test_search_and_notes_skip_drafts_and_trash(self):
        Course.objects.filter(pk=self.course.pk).update(invite_only=True)
        self.assertEqual((self.found("maxfiy"), self.found("qoralama")), ([], []))
        self.draft.publish_at = timezone.now()
        self.draft.save()
        self.assertEqual(len(self.found("maxfiy")), 1)
        LessonNote.objects.create(student=self.student, topic=self.draft, text="yodda tut")
        item = trash.move(self.draft, self.teacher)
        self.login(self.student)
        self.assertEqual(self.found("maxfiy"), [])
        self.assertNotContains(self.client.get(reverse("study:notes")), "yodda tut")
        self.assertEqual(self.client.post(reverse("study:note_save", args=[self.draft.pk]), {"text": "x"}).status_code, 404)
        trash.restore(item)
        self.assertContains(self.client.get(reverse("study:notes")), "yodda tut")

    def test_closed_course_trial_lesson(self):
        Course.objects.filter(pk=self.course.pk).update(trial_topic=self.draft)
        self.client.logout()
        for closed, at, status in ((False, None, False), (False, timezone.now(), True), (True, timezone.now(), False)):
            Course.objects.filter(pk=self.course.pk).update(invite_only=closed)
            Topic.objects.filter(pk=self.draft.pk).update(publish_at=at)
            self.assertEqual(self.client.get(self.draft.get_absolute_url()).status_code == 200, status, (closed, at))
            self.assertEqual(self.draft.get_absolute_url() in self.client.get("/sitemap.xml").content.decode(), status)

    def test_new_kinds_are_regraded(self):
        quiz, _ = mk_quiz(self.course, kind="module", module=self.ctx.m1, n=0, max_attempts=1)

        def ask(kind, *rows):
            q = Question.objects.create(quiz=quiz, text=f"Savol {kind}", kind=kind, order=quiz.questions.count() + 1)
            return q, [q.choices.create(text=text, match=match, is_correct=True, order=i) for i, (text, match) in enumerate(rows, start=1)]

        short, _ = ask("short", ("list", ""))
        order, steps = ask("order", ("<p>a</p>", ""), ("<p>b</p>", ""))
        match, pairs = ask("match", ("<p>x</p>", "1"), ("<p>y</p>", "2"))
        self.login(self.student)
        page = begin(self.client, quiz)
        self.assertEqual(page.status_code, 200)
        session = QuizSession.objects.get(quiz=quiz, student=self.student)
        given = {f"q_{short.pk}": "ro'yxat", f"q_{order.pk}": [display.code(c) for c in reversed(steps)],
                 f"q_{match.pk}": [f"{pairs[0].pk}:{display.code(pairs[1])}", f"{pairs[1].pk}:{display.code(pairs[0])}"]}      # x — «2», y — «1»
        self.client.post(reverse("assessments:quiz_take", args=[quiz.pk]), {**given, "session": session.pk})
        attempt = Attempt.objects.get(quiz=quiz, student=self.student)
        self.assertEqual(attempt.score, 0)

        def fix(q, rows, new=()):
            data = {"text": q.text, "kind": q.kind, "points": 1, "explanation": "", "choices-TOTAL_FORMS": len(rows) + len(new), "choices-INITIAL_FORMS": len(rows)}
            for i, row in enumerate([*rows, *new]):
                data |= {f"choices-{i}-{k}": v for k, v in row.items()}
            regrade = reverse("assessments:question_regrade", args=[q.pk])
            self.assertRedirects(self.as_teacher(reverse("assessments:question_edit", args=[q.pk]), **data), regrade)
            self.assertContains(self.client.get(regrade), "1 talabaning bali özgaradi")
            self.client.post(regrade)
            attempt.refresh_from_db()
            return round(attempt.score)

        old = short.choices.get()
        self.assertEqual(fix(short, [{"id": old.pk, "question": short.pk, "plain": "list"}], [{"plain": "ro'yxat"}]), 33)
        self.assertEqual(fix(order, [{"id": c.pk, "question": order.pk, "text": c.text, "order": n} for c, n in zip(steps, (2, 1))]), 67)
        self.assertEqual(fix(match, [{"id": c.pk, "question": match.pk, "text": c.text, "match": n} for c, n in zip(pairs, "21")]), 100)
        self.assertEqual(GradeChange.objects.filter(quiz=quiz, student=self.student).count(), 3)

    def test_swapped_pairs_in_a_started_quiz(self):
        """Talaba testni ishlab turganda o'qituvchi juftlarni almashtirsa, talabaning tanlagani o'zgarmaydi."""
        quiz, _ = mk_quiz(self.course, kind="module", module=self.ctx.m1, n=0)
        q = Question.objects.create(quiz=quiz, text="Savol", kind="match")
        x, y = (q.choices.create(text=t, match=m, is_correct=True, order=i) for i, (t, m) in enumerate((("x", "1"), ("y", "2"))))
        session = QuizSession.objects.create(quiz=quiz, student=self.student, question_ids=[q.pk], answers={str(q.pk): [f"{x.pk}:{y.pk}"]})
        old = regrade.pair_texts(q)
        x.match, y.match = "2", "bir"                      # «2» boshqa qatorga o'tdi, ikkinchisi tuzatildi
        x.save(), y.save()
        regrade.follow_pairs(q, old)
        session.refresh_from_db()
        self.assertEqual(session.answers, {str(q.pk): [f"{x.pk}:{x.pk}"]})


class DeletedAccountTests(TempMedia, BaseTest):
    def test_files_of_trashed_work_go_too(self):
        teacher, student = mk_user("ustoz", "teacher"), mk_user("ali")
        ctx = full_course(teacher)
        enroll(ctx.course, student)
        sub = submit(ctx.a1, student, CODE_A)
        name, storage = sub.zip_file.name, sub.zip_file.storage
        trash.move(ctx.a1, teacher)
        self.assertTrue(storage.exists(name))
        with self.captureOnCommitCallbacks(execute=True):
            delete_account(student)
        self.assertFalse(storage.exists(name))
        self.assertFalse(Submission.everything.filter(pk=sub.pk).exists())


class CodeTrialAccessTests(CodeBase):
    def test_draft_and_trashed_tasks_cannot_be_tried(self):
        url = reverse("assessments:code_try", args=[self.a.pk])
        topic = Topic.objects.filter(module__course=self.ctx.course).first()
        Assignment.objects.filter(pk=self.a.pk).update(topic=topic, module=None, kind="topic")
        Topic.objects.filter(pk=topic.pk).update(publish_at=None)
        self.login(self.student)
        self.assertEqual(self.client.post(url, {"text": "<p>x</p>"}).status_code, 400)
        trash.move(Assignment.objects.get(pk=self.a.pk), self.teacher)
        self.assertEqual(self.client.post(url, {"text": "<p>x</p>"}).status_code, 404)
