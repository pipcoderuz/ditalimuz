"""Yangi savol turlari: qisqa javob, juftlash, tartiblash, «kod nima chiqaradi?»."""
import re

from django.urls import reverse

from assessments import bank, display
from assessments.grading import clean_choices, is_right
from assessments.models import Attempt, PracticeAnswer, Question, QuizSession
from courses.duplicate import duplicate_course

from .helpers import begin
from .test_quiz_sessions import Base


class KindsBase(Base):
    def ask(self, kind, *rows, quiz=None, **kw):
        quiz = quiz or self.quiz(n=0, max_attempts=1)[0]
        q = Question.objects.create(quiz=quiz, text=f"Savol {kind}", kind=kind, order=quiz.questions.count() + 1, **kw)
        for i, row in enumerate(rows, start=1):
            text, match = row if isinstance(row, tuple) else (row, "")
            q.choices.create(text=text, match=match, is_correct=True, order=i)
        return q

    def right(self, q, *values):
        return is_right(q, clean_choices(q, values))


class GradingTests(KindsBase):
    def test_short(self):
        q = self.ask("short", "o'zgaruvchi", "3.14", "print()")
        for text in ("O‘zgaruvchi", "  özgaruvchi ", "o`zgaruvchi", "3,14", "Print()"):
            self.assertTrue(self.right(q, text), text)
        for text in ("ozgaruvchi", "3.1", "314", "", " ", "print"):
            self.assertFalse(self.right(q, text), text)
        q.case_sensitive = True
        self.assertTrue(self.right(q, "print()"))
        self.assertFalse(self.right(q, "Print()"))
        self.assertEqual(clean_choices(q, ["a\x00" + "b" * 900]), ["a" + "b" * 499])

    def test_output(self):
        q = self.ask("output", "<class 'int'>\n1  2")
        self.assertTrue(self.right(q, "<class ’int’>  \r\n1  2\r\n\r\n"))
        for text in ("<class 'int'>\n1 2", "<Class 'int'>\n1  2", "<class 'int'>", " <class 'int'>\n1  2"):
            self.assertFalse(self.right(q, text), text)

    def test_match(self):
        q = self.ask("match", ("5", "int"), ("7", "int"), ("'a'", "str"))
        a, b, c = [x.pk for x in q.choices.all()]
        self.assertTrue(self.right(q, f"{a}:{a}", f"{b}:{b}", f"{c}:{c}"))
        self.assertTrue(self.right(q, f"{a}:{b}", f"{b}:{a}", f"{c}:{c}"))          # bir xil yozilgan juft
        self.assertFalse(self.right(q, f"{a}:{a}", f"{b}:{b}"))
        self.assertFalse(self.right(q, f"{a}:{c}", f"{b}:{b}", f"{c}:{a}"))
        self.assertEqual(clean_choices(q, [f"{a}:999999", "x:y", "5", f"999999:{a}"]), [])

    def test_order(self):
        q = self.ask("order", "a", "}", "b", "}")
        a, x, b, y = [c.pk for c in q.choices.all()]
        self.assertTrue(self.right(q, a, x, b, y))
        self.assertTrue(self.right(q, a, y, b, x))
        self.assertFalse(self.right(q, x, a, b, y))
        self.assertFalse(self.right(q, a, x, b))
        for _ in range(30):
            self.assertFalse(is_right(q, display.shuffled(q)))

    def test_answer_of_another_kind_is_wrong_not_an_error(self):
        """O'qituvchi savol turini talabalar javob bergandan keyin o'zgartirgan."""
        for kind in Question.Kind.values:
            q = self.ask(kind, ("a", "1"), ("b", "2"))
            for old in ([1], ["a:b"], ["1:2"], ["matn"], []):
                self.assertFalse(is_right(q, old), (kind, old))
                display.review(q, old)
                display.prepare(q, (), old)


class TakingTests(KindsBase):
    def setUp(self):
        super().setUp()
        self.test, _ = self.quiz(n=0, max_attempts=1)
        self.short = self.ask("short", "tuple", quiz=self.test)
        self.output = self.ask("output", "<b>\n2", quiz=self.test)
        self.match = self.ask("match", ("<p>[]</p>", "list"), ("<p>()</p>", "tuple-jufti"), quiz=self.test)
        self.order = self.ask("order", "<p>bir</p>", "<p>ikki</p>", "<p>uch</p>", quiz=self.test)

    def good(self):
        pairs = [f"{c.pk}:{display.code(c)}" for c in self.match.choices.all()]
        return {f"q_{self.short.pk}": "Tuple", f"q_{self.output.pk}": "<b>\r\n2", f"q_{self.match.pk}": pairs,
                f"q_{self.order.pk}": [display.code(c) for c in self.order.choices.all()]}

    def test_page_does_not_give_answers_away(self):
        page = begin(self.client, self.test).content.decode()
        self.assertNotIn("&lt;b&gt;", page)
        self.assertNotIn('value="tuple"', page)
        for c in self.order.choices.all():
            self.assertNotIn(f'value="{c.pk}"', page)
        for c in self.match.choices.all():
            self.assertNotIn(f"{c.pk}:{c.pk}", page)
        shown = re.findall(r"<p>(bir|ikki|uch)</p>", page)
        self.assertNotEqual(shown, ["bir", "ikki", "uch"])
        self.assertEqual(shown, re.findall(r"<p>(bir|ikki|uch)</p>", begin(self.client, self.test).content.decode()))      # yangilansa ham o'sha tartib

    def test_guessed_ids_are_refused(self):
        begin(self.client, self.test)
        ids = [c.pk for c in self.order.choices.all()]
        self.save(self.test, self.order, *ids)
        self.save(self.test, self.match, *[f"{c.pk}:{c.pk}" for c in self.match.choices.all()])
        self.assertEqual(set(map(str, QuizSession.objects.get(quiz=self.test).answers.values())), {"[]"})

    def test_answers_are_saved_and_shown_again(self):
        begin(self.client, self.test)
        for q in (self.short, self.output, self.match, self.order):
            values = self.good()[f"q_{q.pk}"]
            self.assertEqual(self.save(self.test, q, *([values] if isinstance(values, str) else values)).status_code, 200)
        page = begin(self.client, self.test)
        self.assertContains(page, 'value="Tuple"')
        self.assertContains(page, "\n&lt;b&gt;\n2</textarea>")
        self.assertContains(page, " selected>", count=2)
        self.assertEqual(re.findall(r"<p>(bir|ikki|uch)</p>", page.content.decode()), ["bir", "ikki", "uch"])
        QuizSession.objects.get(quiz=self.test)
        self.expire_and_check()

    def expire_and_check(self):
        """Vaqti tugagan testda saqlangan javoblar baholanadi."""
        self.expire(self.test)
        self.client.get(self.url(self.test))
        self.assertEqual(Attempt.objects.get(quiz=self.test).score, 100)

    def test_submit_and_result(self):
        session = begin(self.client, self.test).context["session"]
        data = self.good() | {f"q_{self.short.pk}": "<i>ro'yxat</i>"}
        resp = self.client.post(self.url(self.test), {"session": session.pk, **data}, follow=True)
        self.assertEqual(Attempt.objects.get(quiz=self.test).score, 75)
        self.assertContains(resp, "&lt;i&gt;ro&#x27;yxat&lt;/i&gt;")
        self.assertContains(resp, "&lt;b&gt;\n2</pre>")

    def test_practice(self):
        session = begin(self.client, self.test).context["session"]
        self.client.post(self.url(self.test), {"session": session.pk})
        page = self.client.get(reverse("assessments:practice", args=[self.course.slug]))
        self.assertEqual({q.pk for q in page.context["questions"]}, {self.short.pk, self.output.pk, self.match.pk, self.order.pk})
        for q in (self.short, self.output, self.match, self.order):
            resp = self.client.post(reverse("assessments:practice_check", args=[self.course.slug, q.pk]), {"choice": self.good()[f"q_{q.pk}"]})
            self.assertContains(resp, "badge-green")
        self.assertEqual(PracticeAnswer.objects.filter(is_correct=True).count(), 4)

    def test_teacher_sees_answers(self):
        self.login(self.teacher)
        page = self.client.get(self.test.get_absolute_url())
        for text in ("Juftlaş", "Tartiblaş", "tuple-jufti", "&lt;b&gt;\n2"):
            self.assertContains(page, text)


class EditTests(KindsBase):
    def setUp(self):
        super().setUp()
        self.login(self.teacher)
        self.home, _ = self.quiz(n=0)

    def send(self, kind, rows, question=None, old=0, **extra):
        data = {"text": "<p>Savol</p>", "kind": kind, "points": 1, "explanation": "", "choices-TOTAL_FORMS": len(rows), "choices-INITIAL_FORMS": old, **extra}
        for i, row in enumerate(rows):
            data |= {f"choices-{i}-{k}": v for k, v in row.items()}
        url = reverse("assessments:question_edit", args=[question.pk]) if question else reverse("assessments:question_create", args=[self.home.pk])
        return self.client.post(url, data)

    def test_create_each_kind(self):
        self.send("short", [{"plain": "  bir   xil "}, {"plain": ""}], case_sensitive="on")
        self.send("output", [{"plain": "<class 'int'>\r\n  x"}])
        self.send("match", [{"text": "<p>a</p>", "match": "1"}, {"text": "<p>b</p>", "match": "2"}, {}])
        self.send("order", [{"text": "<p>ikki</p>", "order": 2}, {"text": "<p>bir</p>", "order": 1}, {"order": 3}])
        short, output, match, order = self.home.questions.all()
        self.assertEqual((short.case_sensitive, [c.text for c in short.choices.all()]), (True, ["bir xil"]))
        self.assertEqual([c.text for c in output.choices.all()], ["<class 'int'>\n  x"])
        self.assertEqual([(c.text, c.match) for c in match.choices.all()], [("<p>a</p>", "1"), ("<p>b</p>", "2")])
        self.assertEqual([c.text for c in order.choices.all()], ["<p>bir</p>", "<p>ikki</p>"])
        self.assertTrue(all(c.is_correct for q in (short, output, match, order) for c in q.choices.all()))
        page = self.client.get(reverse("assessments:question_edit", args=[output.pk]))
        self.assertContains(page, "&lt;class &#x27;int&#x27;&gt;\n  x</textarea>")

    def test_incomplete_questions_are_refused(self):
        for kind, rows in (("short", [{"text": "<p>boshqa maydon</p>"}]), ("output", [{"plain": " \n "}]), ("match", [{"text": "a", "match": "1"}]),
                           ("match", [{"text": "a", "match": "1"}, {"text": "b"}]), ("match", [{"text": "a", "match": "1"}, {"text": "b", "match": "1"}]),
                           ("order", [{"text": "a"}, {"text": "a"}]), ("single", [{"text": "a"}, {"text": "b"}]), ("yoq", [{"text": "a"}, {"text": "b"}])):
            self.assertEqual(self.send(kind, rows).status_code, 200, (kind, rows))
        self.assertFalse(self.home.questions.exists())

    def test_change_kind(self):
        q = self.ask("order", "<p>a</p>", "<p>b</p>", quiz=self.home)
        ids = [c.pk for c in q.choices.all()]
        old = [{"id": pk, "question": q.pk, "text": t} for pk, t in zip(ids, ("<p>a</p>", "<p>b</p>"))]
        self.send("short", [{**old[0], "plain": "javob"}, old[1]], q, old=2)
        q.refresh_from_db()
        self.assertEqual((q.kind, [c.text for c in q.choices.all()]), ("short", ["javob"]))

    def test_copies_keep_everything(self):
        self.ask("match", ("a", "1"), ("b", "2"), quiz=self.home)
        self.ask("output", "<b>", quiz=self.home)
        self.ask("output", "<i>", quiz=self.home).__class__.objects.filter(kind="output").update(text="Bir xil matn")
        self.assertEqual(bank.copy(self.home.questions.all(), bank=self.course), (3, 0))
        self.assertEqual(bank.copy(self.home.questions.all(), bank=self.course), (0, 3))
        self.assertEqual([(c.match, c.order) for c in bank.questions(self.course).get(kind="match").choices.all()], [("1", 1), ("2", 2)])
        self.assertContains(self.client.get(reverse("assessments:bank", args=[self.course.slug])), "→ 2")
        copy = duplicate_course(self.course, "nusxa-2")
        self.assertEqual(Question.objects.get(quiz__course=copy, kind="match").choices.last().match, "2")
