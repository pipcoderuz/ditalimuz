"""Boshlangan test serverda: saqlangan javoblar, vaqt, aralashtirish; savollar banki va xatolar ustida mashq."""
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from assessments import bank
from assessments.models import Attempt, AttemptAnswer, PracticeAnswer, Question, QuizDraw, QuizSession
from courses.duplicate import duplicate_course
from courses.models import Enrollment, TopicProgress

from .helpers import BaseTest, answers, begin, enroll, full_course, mk_quiz, mk_user, pass_pretest, take


class Base(BaseTest):
    def setUp(self):
        self.teacher, self.student, self.other = mk_user("t1", "teacher"), mk_user("s1"), mk_user("s2")
        self.ctx = full_course(self.teacher)
        self.course = self.ctx.course
        for s in (self.student, self.other):
            enroll(self.course, s)
            pass_pretest(self.ctx, s)
            for t in (self.ctx.t1, self.ctx.t2):
                TopicProgress.objects.create(student=s, topic=t)
        self.login(self.student)

    def quiz(self, **kw):
        return mk_quiz(self.course, self.ctx.m1, **kw)

    def url(self, quiz, name="quiz_take"):
        return reverse(f"assessments:{name}", args=[quiz.pk])

    def save(self, quiz, question, *choices, session=None):
        session = session or QuizSession.objects.get(quiz=quiz, student=self.student).pk
        return self.client.post(self.url(quiz, "quiz_save"), {"session": session, "question": question.pk, "choice": choices})

    def expire(self, quiz, seconds=3600):
        QuizSession.objects.filter(quiz=quiz).update(started_at=timezone.now() - timedelta(seconds=seconds + 300), ends_at=timezone.now() - timedelta(seconds=seconds))

    def in_bank(self, n=1, **kw):
        found = []
        for i in range(n):
            q = Question.objects.create(bank=self.course, text=f"Bank {Question.objects.count()}", **kw)
            q.choices.create(text="ha", is_correct=True)
            q.choices.create(text="yo'q")
            found.append(q)
        return found


class SessionTests(Base):
    def test_only_the_start_button_begins_the_quiz(self):
        quiz, _ = self.quiz(time_limit_minutes=5)
        self.assertRedirects(self.client.get(self.url(quiz)), quiz.get_absolute_url())
        self.assertFalse(QuizSession.objects.exists())
        self.assertEqual(begin(self.client, quiz).status_code, 200)
        self.assertEqual(QuizSession.objects.count(), 1)
        self.assertEqual(Attempt.objects.filter(quiz=quiz).count(), 0)

    def test_answers_and_clock_survive_reload(self):
        quiz, items = self.quiz(time_limit_minutes=10)
        begin(self.client, quiz)
        QuizSession.objects.update(ends_at=timezone.now() + timedelta(seconds=200))
        q, good, bad = items[0]
        self.assertLessEqual(self.save(quiz, q, good).json()["left"], 200)
        page = begin(self.client, quiz)               # «boshlash» yana bosilsa ham test qaytadan boshlanmaydi
        self.assertContains(page, f'value="{good}" autocomplete="off" checked')
        self.assertNotContains(page, f'value="{bad}" autocomplete="off" checked')
        self.assertLessEqual(page.context["seconds_left"], 200)
        detail = self.client.get(quiz.get_absolute_url())
        self.assertContains(detail, "Testni davom ettiriş")
        self.assertContains(detail, "Saqlangan javoblar: 1")

    def test_expired_quiz_is_graded_from_saved_answers_and_counts(self):
        quiz, items = self.quiz(time_limit_minutes=5, max_attempts=1)
        session = begin(self.client, quiz).context["session"]
        self.save(quiz, items[0][0], items[0][1])
        self.expire(quiz)
        resp = self.client.post(self.url(quiz), {"session": session.pk, **answers(items, [True, True])}, follow=True)
        self.assertContains(resp, "Test vaqti tugadi")
        at = Attempt.objects.get(quiz=quiz)
        self.assertEqual((at.score, at.duration_seconds), (50, 300))         # kech yuborilgan ikkinchi javob olinmaydi
        self.assertLess(at.submitted_at, timezone.now() - timedelta(minutes=50))
        self.assertRedirects(begin(self.client, quiz), quiz.get_absolute_url())
        self.assertEqual(Attempt.objects.filter(quiz=quiz).count(), 1)

    def test_answer_sent_right_at_the_end_is_accepted(self):
        quiz, items = self.quiz(time_limit_minutes=5)
        session = begin(self.client, quiz).context["session"]
        self.expire(quiz, seconds=5)
        self.client.post(self.url(quiz), {"session": session.pk, **answers(items, [True, True])})
        self.assertEqual(Attempt.objects.get(quiz=quiz).score, 100)

    def test_expired_quiz_is_closed_on_course_and_teacher_pages(self):
        quiz, items = self.quiz(time_limit_minutes=5, max_attempts=0)
        for page in (self.course.get_absolute_url(), reverse("analytics:course_analytics", args=[self.course.slug]), reverse("assessments:desk_course", args=[self.course.slug])):
            self.login(self.student)
            begin(self.client, quiz)
            self.expire(quiz)
            before = Attempt.objects.filter(quiz=quiz).count()
            if page != self.course.get_absolute_url():
                self.login(self.teacher)
            self.assertEqual(self.client.get(page).status_code, 200)
            self.assertEqual(Attempt.objects.filter(quiz=quiz).count(), before + 1, page)

    def test_double_submit_makes_one_attempt(self):
        quiz, items = self.quiz(max_attempts=2)
        data = {"session": begin(self.client, quiz).context["session"].pk, **answers(items, [True, True])}
        first = self.client.post(self.url(quiz), data)
        self.assertRedirects(self.client.post(self.url(quiz), data), first.url)
        self.assertEqual(Attempt.objects.filter(quiz=quiz).count(), 1)
        self.assertEqual(self.save(quiz, items[0][0], items[0][1], session=data["session"]).status_code, 409)

    def test_post_without_started_quiz_is_not_graded(self):
        quiz, items = self.quiz()
        self.client.post(self.url(quiz), {"session": 999, **answers(items, [True, True])})
        self.client.post(self.url(quiz), answers(items, [True, True]))
        self.assertFalse(Attempt.objects.filter(quiz=quiz).exists())

    def test_save_ignores_foreign_values(self):
        quiz, items = self.quiz()
        _, foreign = self.quiz()
        session = begin(self.client, quiz).context["session"]
        self.save(quiz, items[0][0], foreign[0][1], "x")
        self.save(quiz, foreign[0][0], foreign[0][1])
        self.assertEqual(QuizSession.objects.get().answers, {str(items[0][0].pk): []})
        self.login(self.other)
        self.assertEqual(self.save(quiz, items[0][0], items[0][1], session=session.pk).status_code, 409)
        self.login(self.teacher)
        self.assertEqual(self.save(quiz, items[0][0], items[0][1], session=session.pk).status_code, 403)

    def test_question_deleted_meanwhile(self):
        quiz, items = self.quiz()
        begin(self.client, quiz)
        items[0][0].delete()
        self.assertEqual(len(self.client.get(self.url(quiz)).context["questions"]), 1)
        items[1][0].delete()
        self.assertRedirects(self.client.get(self.url(quiz)), quiz.get_absolute_url())
        self.assertFalse(QuizSession.objects.exists())

    def test_shuffled_order_is_kept_and_differs_between_students(self):
        quiz, items = self.quiz(n=12, shuffle_questions=True, shuffle_choices=True)
        first = begin(self.client, quiz).context["questions"]
        again = self.client.get(self.url(quiz)).context["questions"]
        self.assertEqual([[c.pk for c in q.shown] for q in first], [[c.pk for c in q.shown] for q in again])
        self.assertNotEqual([q.pk for q in first], [q.pk for q, _, _ in items])
        self.assertTrue(any([c.pk for c in q.shown] != sorted(c.pk for c in q.shown) for q in first))
        self.login(self.other)
        self.assertNotEqual([q.pk for q in first], [q.pk for q in begin(self.client, quiz).context["questions"]])

    def test_not_shuffled_by_default(self):
        quiz, items = self.quiz(n=8)
        self.assertEqual([q.pk for q in begin(self.client, quiz).context["questions"]], [q.pk for q, _, _ in items])


class BankTests(Base):
    def setUp(self):
        super().setUp()
        self.list_url = reverse("assessments:bank", args=[self.course.slug])
        self.action_url = reverse("assessments:bank_action", args=[self.course.slug])

    def test_question_lives_in_exactly_one_place(self):
        quiz, _ = self.quiz()
        for kw in ({}, {"quiz": quiz, "bank": self.course}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Question.objects.create(text="?", **kw)

    def test_random_questions_by_rule_without_repeats(self):
        easy = self.in_bank(6, topic=self.ctx.t1, difficulty="easy")
        self.in_bank(5, topic=self.ctx.t2)
        quiz, items = self.quiz(n=1)
        QuizDraw.objects.create(quiz=quiz, count=8)
        QuizDraw.objects.create(quiz=quiz, topic=self.ctx.t1, difficulty="easy", count=3)
        for _ in range(5):
            picked = [q.pk for q in bank.draw(quiz)]
            self.assertEqual((len(picked), len(set(picked))), (11, 11))
            self.assertGreaterEqual(len({q.pk for q in easy} & set(picked)), 3)
        page = begin(self.client, quiz)
        self.assertEqual(len(page.context["questions"]), 12)
        self.assertEqual(page.context["questions"][0].pk, items[0][0].pk)

    def test_retry_gets_unseen_questions_first(self):
        found = self.in_bank(6)
        quiz, _ = self.quiz(n=0)
        QuizDraw.objects.create(quiz=quiz, count=3)
        take(self.client, quiz, {})
        take(self.client, quiz, {})
        self.assertEqual(set(AttemptAnswer.objects.filter(attempt__quiz=quiz).values_list("question", flat=True)), {q.pk for q in found})
        self.assertEqual(Attempt.objects.filter(quiz=quiz).count(), 2)

    def test_bank_answer_is_graded_and_shown_in_statistics(self):
        q = self.in_bank(1, competency=self.ctx.comps[0])[0]
        quiz, _ = self.quiz(n=0)
        QuizDraw.objects.create(quiz=quiz, count=5)            # bankda kamroq bo'lsa, borlari tushadi
        take(self.client, quiz, {f"q_{q.pk}": q.choices.get(is_correct=True).pk})
        at = Attempt.objects.get(quiz=quiz)
        self.assertEqual(at.score, 100)
        self.assertContains(self.client.get(at.get_absolute_url()), "Bank")
        self.login(self.teacher)
        self.assertContains(self.client.get(reverse("analytics:course_analytics", args=[self.course.slug]) + "?bolim=qiyin"), q.text)

    def test_rule_added_and_removed_on_quiz_page(self):
        self.login(self.teacher)
        self.in_bank(2, topic=self.ctx.t1)
        quiz, _ = self.quiz(n=0)
        add = self.url(quiz, "draw_add")
        self.client.post(add, {"count": 0})
        self.assertFalse(quiz.draws.exists())
        self.client.post(add, {"count": 5, "topic": self.ctx.t1.pk})
        page = self.client.get(quiz.get_absolute_url())
        self.assertContains(page, "Bankda mos savollar: 2")
        self.assertContains(page, "yetarli emas")
        self.client.post(reverse("assessments:draw_delete", args=[quiz.draws.get().pk]))
        self.assertFalse(quiz.draws.exists())

    def test_filters_and_search(self):
        self.login(self.teacher)
        a = self.in_bank(1, topic=self.ctx.t1, difficulty="hard", competency=self.ctx.comps[0])[0]
        b = self.in_bank(1)[0]
        for query, found in (("", {a, b}), ("?mavzu=yoq", {b}), (f"?mavzu={self.ctx.t1.pk}", {a}), (f"?komp={self.ctx.comps[0].pk}", {a}),
                             ("?daraja=hard", {a}), (f"?q={b.text.lower().replace(' ', '+')}", {b}), ("?q=yoqsavol", set()), ("?mavzu=x&daraja=zz", {a, b})):
            self.assertEqual(set(self.client.get(self.list_url + query).context["page"].object_list), found, query)

    def test_copying_both_ways_skips_repeats(self):
        self.login(self.teacher)
        quiz, items = self.quiz(n=3)
        for _ in range(2):
            self.client.post(self.url(quiz, "quiz_to_bank"))
        self.assertEqual((bank.questions(self.course).count(), quiz.questions.count()), (3, 3))
        self.assertEqual(bank.questions(self.course).first().choices.count(), 2)
        target, _ = self.quiz(n=0)
        data = {"pick": [q.pk for q in bank.questions(self.course)], "amal": "test", "test": target.pk}
        for _ in range(2):
            self.assertRedirects(self.client.post(self.action_url, data), target.get_absolute_url())
        self.assertEqual(target.questions.count(), 3)
        self.assertEqual(bank.questions(self.course).count(), 3)

    def test_mark_and_delete_selected(self):
        self.login(self.teacher)
        used, free = self.in_bank(2)
        at = Attempt.objects.get(quiz=self.ctx.pre, student=self.student)
        AttemptAnswer.objects.create(attempt=at, question=used)
        picked = {"pick": [used.pk, free.pk]}
        self.client.post(self.action_url, {**picked, "amal": "belgi", "mavzu": self.ctx.t2.pk, "daraja": "hard"})
        self.assertEqual({(q.topic_id, q.difficulty) for q in bank.questions(self.course)}, {(self.ctx.t2.pk, "hard")})
        self.client.post(self.action_url, {**picked, "amal": "ochir"})
        self.assertEqual(bank.questions(self.course).count(), 0)
        self.assertTrue(AttemptAnswer.objects.filter(question=used).exists())      # talaba natijasi buzilmaydi
        self.assertFalse(Question.objects.filter(pk=free.pk).exists())

    def test_write_question_and_add_another(self):
        self.login(self.teacher)
        url = reverse("assessments:bank_question_create", args=[self.course.slug])
        form = {"text": "<p>Yangi</p>", "kind": "single", "points": 1, "topic": self.ctx.t1.pk, "difficulty": "hard", "competency": "", "explanation": "",
                "choices-TOTAL_FORMS": 2, "choices-INITIAL_FORMS": 0, "choices-0-text": "a", "choices-0-is_correct": "on", "choices-1-text": "b"}
        resp = self.client.post(url, {**form, "yana": "1"}, follow=True)
        q = bank.questions(self.course).get()
        self.assertEqual((q.topic, q.difficulty, q.quiz), (self.ctx.t1, "hard", None))
        self.assertEqual(str(resp.context["form"]["topic"].value()), str(self.ctx.t1.pk))
        self.assertRedirects(self.client.post(reverse("assessments:question_edit", args=[q.pk]), {
            **form, "difficulty": "easy", "choices-INITIAL_FORMS": 2, **{f"choices-{i}-id": c.pk for i, c in enumerate(q.choices.all())},
            **{f"choices-{i}-question": q.pk for i in range(2)}}), self.list_url)
        q.refresh_from_db()
        self.assertEqual((q.difficulty, q.bank), ("easy", self.course))

    def test_import_into_bank(self):
        self.login(self.teacher)
        url = reverse("assessments:bank_import", args=[self.course.slug])
        f = SimpleUploadedFile("s.txt", "1. Birinchi?\n*A) ha\nB) yo'q\n\n2. Ikkinchi?\nA) ha\n*B) yo'q\n".encode())
        self.client.post(url, {"file": f, "text": "", "topic": self.ctx.t2.pk, "difficulty": "easy"})
        self.assertRedirects(self.client.post(f"{url}korish/", {"pick": ["0", "1"]}), self.list_url)
        self.assertEqual([(q.topic, q.difficulty) for q in bank.questions(self.course)], [(self.ctx.t2, "easy")] * 2)

    def test_course_copy_takes_bank_and_rules(self):
        self.in_bank(2, topic=self.ctx.t1, competency=self.ctx.comps[0])
        quiz, _ = self.quiz(n=0)
        QuizDraw.objects.create(quiz=quiz, topic=self.ctx.t1, count=2)
        new = duplicate_course(self.course, "nusxa")
        self.assertEqual({(q.topic.module.course, q.competency.course) for q in bank.questions(new)}, {(new, new)})
        rule = QuizDraw.objects.get(quiz__course=new)
        self.assertEqual(rule.topic.module.course, new)
        self.assertEqual(len(bank.draw(rule.quiz)), 2)

    def test_only_course_teachers(self):
        q = self.in_bank()[0]
        quiz, _ = self.quiz()
        rule = QuizDraw.objects.create(quiz=quiz)
        for user in (self.student, mk_user("t9", "teacher")):
            self.login(user)
            slug = [self.course.slug]
            for name, args in (("bank", slug), ("bank_question_create", slug), ("bank_import", slug), ("bank_import_preview", slug), ("question_edit", [q.pk])):
                self.assertEqual(self.client.get(reverse(f"assessments:{name}", args=args)).status_code, 403, name)
            for name, args in (("bank_action", slug), ("quiz_to_bank", [quiz.pk]), ("draw_add", [quiz.pk]), ("draw_delete", [rule.pk])):
                self.assertEqual(self.client.post(reverse(f"assessments:{name}", args=args)).status_code, 403, name)


class PracticeTests(Base):
    def setUp(self):
        super().setUp()
        self.page = reverse("assessments:practice", args=[self.course.slug])

    def check(self, question, *choices):
        return self.client.post(reverse("assessments:practice_check", args=[self.course.slug, question.pk]), {"choice": choices})

    def failed_quiz(self):
        quiz, items = self.quiz(n=3, pass_score=60, comps=self.ctx.comps)
        take(self.client, quiz, answers(items, [True, True, False]))        # o'tdi, bitta xato
        return quiz, items[2]

    def test_mistakes_stay_closed_until_answers_are_open(self):
        quiz, items = self.quiz(max_attempts=2)
        take(self.client, quiz, answers(items, [False, False]))
        self.assertEqual(self.client.get(self.page).context["questions"], [])
        self.assertEqual(self.check(items[0][0], items[0][1]).status_code, 404)
        take(self.client, quiz, answers(items, [True, False]))
        self.assertEqual([q.pk for q in self.client.get(self.page).context["questions"]], [items[1][0].pk])     # oxirgi javobi xato bo'lgani

    def test_pretest_answers_never_leak(self):
        wrong = Attempt.objects.get(quiz=self.ctx.pre, student=self.student).answers.filter(is_correct=False).first().question
        self.assertEqual(self.client.get(self.page).context["questions"], [])
        self.assertEqual(self.check(wrong, wrong.choices.first().pk).status_code, 404)

    def test_practice_does_not_change_grades(self):
        quiz, (q, good, bad) = self.failed_quiz()
        Question.objects.filter(pk=q.pk).update(explanation="Sababi shu")
        before = list(Attempt.objects.values_list("pk", "score"))
        self.assertEqual(self.check(q).status_code, 400)
        resp = self.check(q, bad)
        self.assertContains(resp, "Sababi şu".replace("ş", "sh"))
        self.assertContains(resp, "Notöğri")
        self.assertEqual(len(self.client.get(self.page).context["questions"]), 1)
        self.assertContains(self.check(q, good), "Bu xato tuzatildi")
        self.assertContains(self.client.get(self.page), "Hamma xatolar tuzatildi")
        self.assertEqual(list(Attempt.objects.values_list("pk", "score")), before)
        self.assertEqual(PracticeAnswer.objects.count(), 2)

    def test_same_mistake_after_practice_opens_again(self):
        quiz, (q, good, bad) = self.failed_quiz()
        self.check(q, good)
        take(self.client, quiz, {f"q_{q.pk}": bad})
        self.assertIn(q.pk, [x.pk for x in self.client.get(self.page).context["questions"]])

    def test_links_and_statistics(self):
        quiz, (q, good, _) = self.failed_quiz()
        for url in (quiz.get_absolute_url(), Attempt.objects.get(quiz=quiz).get_absolute_url(), self.ctx.t1.get_absolute_url()):
            self.assertContains(self.client.get(url), self.page)
        stats = reverse("analytics:student_stats_me", args=[self.course.slug])
        self.assertContains(self.client.get(stats), "Tuzatilgan xatolar: 0/1")
        self.check(q, good)
        self.assertContains(self.client.get(stats), "Tuzatilgan xatolar: 1/1")
        self.login(self.teacher)
        self.assertContains(self.client.get(reverse("analytics:student_stats", args=[self.course.slug, self.student.pk])), "Tuzatilgan xatolar: 1/1")

    def test_only_enrolled_student_and_own_mistakes(self):
        quiz, (q, good, _) = self.failed_quiz()
        self.login(self.other)
        self.assertEqual(self.check(q, good).status_code, 404)
        self.login(self.teacher)
        self.assertEqual(self.client.get(self.page).status_code, 403)
        Enrollment.objects.get(course=self.course, student=self.student).set_access("removed")
        self.login(self.student)
        self.assertEqual(self.client.get(self.page).status_code, 302)
        self.assertEqual(self.check(q, good).status_code, 404)


class NewPagesTests(Base):
    def test_no_undefined_variables(self):
        from .test_smoke import track_missing_variables, unexpected

        self.in_bank(2, topic=self.ctx.t1, competency=self.ctx.comps[0])
        quiz, items = self.quiz(n=2, time_limit_minutes=5)
        QuizDraw.objects.create(quiz=quiz, count=5)
        done, wrong = self.quiz(n=3, comps=self.ctx.comps)
        take(self.client, done, answers(wrong, [True, True, False]))
        slug = [self.course.slug]
        with track_missing_variables() as misses:
            for page in (quiz.get_absolute_url(), done.get_absolute_url(), reverse("assessments:practice", args=slug)):
                self.assertEqual(self.client.get(page).status_code, 200)
            self.assertEqual(begin(self.client, quiz).status_code, 200)
            self.client.get(quiz.get_absolute_url())
            self.client.post(reverse("assessments:practice_check", args=[*slug, wrong[2][0].pk]), {"choice": wrong[2][2]})
            self.login(self.teacher)
            for page in (quiz.get_absolute_url(), reverse("assessments:bank", args=slug) + f"?test={quiz.pk}", reverse("assessments:bank_question_create", args=slug),
                         reverse("assessments:bank_import", args=slug), reverse("assessments:question_create", args=[quiz.pk])):
                self.assertEqual(self.client.get(page).status_code, 200)
        self.assertEqual(unexpected(misses), set())
