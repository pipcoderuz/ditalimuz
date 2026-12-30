"""Kurs materiallarining ruschasi: sayt tiliga qarab ko'rinishi, formalar va ustunlar aralashib ketmasligi (design/bilingual.py)."""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from assessments import bank
from assessments.display import code, from_page, prepare, review
from assessments.forms import ChoiceFormSet
from assessments.grading import is_right
from assessments.models import Assignment, Attempt, Choice, Question, Quiz
from community.models import Notification
from courses import publishing, readiness
from courses.duplicate import duplicate_course
from courses.models import Competency, Course, Module, Topic, TopicFile
from design.bilingual import both, original, originals
from design.course_form import get_definition
from design.models import FormFieldDef
from gamification.models import Achievement
from telegram.models import TelegramLink, TelegramMessage

from .helpers import BaseTest, answers, enroll, full_course, mk_quiz, mk_user, pass_pretest, take


class Base(BaseTest):
    def setUp(self):
        self.teacher, self.uz, self.ru = mk_user("ustoz", "teacher"), mk_user("ali"), mk_user("vera", language="ru")
        self.ctx = full_course(self.teacher)
        self.course, self.topic, self.module = self.ctx.course, self.ctx.t1, self.ctx.m1
        for s in (self.uz, self.ru):
            enroll(self.course, s)
            pass_pretest(self.ctx, s)

    def page(self, user, url):
        self.login(user)
        response = self.client.get(url if isinstance(url, str) else url.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def speak_russian(self):
        self.teacher.language = "ru"
        self.teacher.save()

    def post(self, name, /, *args, app="courses", **data):
        self.login(self.teacher)
        response = self.client.post(reverse(f"{app}:{name}", args=args), data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["form"].errors)
        return response


class FieldTests(Base):
    def test_language_and_fallback(self):
        t = Topic.objects.create(module=self.module, title="Sikllar", title_ru="Циклы", content="matn")
        self.assertEqual((t.title, t.content), ("Sikllar", "matn"))
        with override("ru"):
            self.assertEqual((t.title, str(t), t.content), ("Циклы", "Циклы", "matn"))
            self.assertEqual(original(t, "title"), "Sikllar")
            self.assertEqual(both(t, "title"), ["Sikllar", "Циклы"])
        self.assertEqual(Topic(content_ru="только русский").content, "только русский")

    def test_saving_on_the_russian_site_keeps_uzbek(self):
        t = Topic.objects.create(module=self.module, title="Sikllar", title_ru="Циклы")
        with override("ru"):
            t.save()
            t.full_clean()
            t.refresh_from_db()
            deferred = Topic.objects.defer("title", "title_ru").get(pk=t.pk)
            self.assertEqual(deferred.title, "Циклы")
            deferred.save()
            with originals():
                Topic.objects.bulk_update([t], ["title"])
        self.assertEqual(Topic.objects.values_list("title", "title_ru").get(pk=t.pk), ("Sikllar", "Циклы"))

    def test_unique_check_uses_the_stored_name(self):
        Competency.objects.create(course=self.course, name="Mantiq", name_ru="Логика")
        with override("ru"):
            Competency(course=self.course, name="Boshqa", name_ru="Логика").full_clean()


class StudentPageTests(Base):
    def test_lesson(self):
        Course.objects.filter(pk=self.course.pk).update(title_ru="Курс по Питону", description_ru="Описание курса")
        Module.objects.filter(pk=self.module.pk).update(title_ru="Первый модуль")
        Topic.objects.filter(pk=self.topic.pk).update(title_ru="Переменные", content="<p>o'zbekcha matn</p>", content_ru="<p>русский текст</p>")
        html = self.page(self.ru, self.topic)
        for text in ("Переменные", "Первый модуль", "русский текст"):
            self.assertIn(text, html)
        self.assertNotIn("o'zbekcha matn", html)
        self.assertIn("Описание курса", self.page(self.ru, self.course))
        html = self.page(self.uz, self.topic)
        self.assertIn("o'zbekcha matn", html)
        self.assertNotIn("Переменные", html)

    def test_video_and_files_do_not_mix(self):
        t = self.topic
        t.video_file, t.video_url_ru = "topic_videos/uz.mp4", "https://youtu.be/ruvideo1234"
        t.save()
        TopicFile.objects.create(topic=t, file=SimpleUploadedFile("dars.pdf", b"1"))
        html = self.page(self.ru, t)
        self.assertIn("embed/ruvideo1234", html)
        self.assertNotIn("uz.mp4", html)
        self.assertIn("dars.pdf", html)                  # ruscha fayl yo'q: o'zbekchasi ko'rinadi
        TopicFile.objects.create(topic=t, file=SimpleUploadedFile("urok.pdf", b"1"), language="ru")
        html = self.page(self.ru, t)
        self.assertIn("urok.pdf", html)
        self.assertNotIn("dars.pdf", html)
        html = self.page(self.uz, t)
        self.assertIn("uz.mp4", html)
        self.assertNotIn("ruvideo1234", html)
        self.assertNotIn("urok.pdf", html)

    def test_russian_video_file_is_served_only_to_students(self):
        self.topic.video_file_ru.save("ru.mp4", SimpleUploadedFile("ru.mp4", b"video"))
        url = self.topic.video_file_ru.url
        self.login(self.ru)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.login(mk_user("begona"))
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_quiz_in_either_language_gives_the_same_result(self):
        quiz, items = mk_quiz(self.course, kind="topic", topic=self.topic, n=1)
        Question.objects.filter(quiz=quiz).update(text_ru="Русский вопрос", explanation="izoh", explanation_ru="пояснение")
        Choice.objects.filter(pk=items[0][1]).update(text_ru="верно")
        for user in (self.uz, self.ru):
            self.login(user)
            result = self.client.get(take(self.client, quiz, answers(items, [True])).url).content.decode()
            self.assertEqual("Русский вопрос" in result, user == self.ru)
            self.assertEqual("пояснение" in result, user == self.ru)
            self.assertEqual("верно" in result, user == self.ru)
        self.assertEqual(set(Attempt.objects.filter(quiz=quiz).values_list("percent", flat=True)), {100.0})

    def test_catalog_search_and_lesson_search(self):
        Course.objects.filter(pk=self.course.pk).update(title_ru="Основы программирования")
        Topic.objects.filter(pk=self.topic.pk).update(title_ru="Переменные")
        self.assertIn("Основы программирования", self.page(self.ru, reverse("courses:course_list") + "?q=Основы"))
        self.assertIn(self.topic.get_absolute_url(), self.page(self.ru, reverse("study:search") + "?q=переменные"))

    def test_notifications_come_in_the_readers_language(self):
        self.course.title_ru = "Курс"
        self.course.save()
        with self.settings(TELEGRAM_BOT_TOKEN="1:x"):
            for n, user in enumerate((self.uz, self.ru), start=1):
                TelegramLink.objects.create(user=user, chat_id=n)
            self.speak_russian()
            draft = Topic.objects.create(module=self.module, title="Funksiyalar", title_ru="Функции", publish_at=None, announced=False)
            self.post("announcements", self.course.slug, text="Salom")
        with override("ru"):
            publishing.set_opening(draft, timezone.now())
        texts = {u: " ".join(Notification.objects.filter(user=u).values_list("text", flat=True)) for u in (self.uz, self.ru)}
        self.assertIn("«Funksiyalar» (Kurs)", texts[self.uz])
        self.assertNotIn("Курс", texts[self.uz])
        self.assertIn("«Функции» (Курс)", texts[self.ru])
        sent = dict(TelegramMessage.objects.filter(text__contains="Salom").values_list("link__user", "text"))
        self.assertIn("Kurs", sent[self.uz.pk])
        self.assertIn("Курс", sent[self.ru.pk])


class QuestionKindTests(Base):
    def question(self, kind, rows):
        q = Question.objects.create(quiz=self.ctx.quiz1, text="s", kind=kind)
        for n, row in enumerate(rows):
            Choice.objects.create(question=q, order=n, is_correct=True, **row)
        return Question.objects.prefetch_related("choices").get(pk=q.pk)

    def test_match_and_order(self):
        match = self.question("match", [{"text": "bir", "match": "one", "match_ru": "один"}, {"text": "ikki", "match": "two", "match_ru": "два"}])
        order = self.question("order", [{"text": "a", "text_ru": "б"}, {"text": "b", "text_ru": "а"}])
        with override("ru"):
            one, two = match.choices.all()
            self.assertEqual({o["text"] for o in prepare(match).options}, {"один", "два"})
            given = from_page(match, [f"{one.pk}:{code(one)}", f"{two.pk}:{code(two)}"])
            self.assertTrue(is_right(match, given))
            self.assertEqual({c.picked for c in prepare(match, answer=given).shown}, {code(one), code(two)})
            self.assertTrue(all(c.ok for c in review(match, given)["rows"]))
            ids = [c.pk for c in order.choices.all()]
            self.assertTrue(is_right(order, ids))
            self.assertFalse(is_right(order, ids[::-1]))

    def test_russian_twins_are_refused(self):
        def errors(**extra):
            data = {"choices-TOTAL_FORMS": 2, "choices-INITIAL_FORMS": 0, "choices-0-text": "bir", "choices-0-match": "katta", "choices-0-match_ru": "большой",
                    "choices-1-text": "ikki", "choices-1-match": "yirik", **extra}
            formset = ChoiceFormSet(data, instance=Question(), kind="match")
            formset.is_valid()
            return formset.non_form_errors()
        self.assertEqual(errors(), [])
        self.assertTrue(errors(**{"choices-1-match_ru": "большой"}))

    def test_copies_keep_both_languages(self):
        q = self.question("single", [{"text": "bir", "text_ru": "один"}])
        Question.objects.filter(pk=q.pk).update(text_ru="вопрос")
        Course.objects.filter(pk=self.course.pk).update(title_ru="Курс")
        with override("ru"):
            bank.copy([Question.objects.get(pk=q.pk)], bank=self.course)
            copy = duplicate_course(Course.objects.get(pk=self.course.pk), slug="nusxa")
        for home in ({"bank": self.course}, {"quiz__course": copy}):
            new = Question.objects.get(text_ru="вопрос", **home)
            self.assertEqual(original(new, "text"), "s")
            self.assertEqual(new.choices.values_list("text", "text_ru").get(), ("bir", "один"))
        self.assertEqual(Course.objects.values_list("title", "title_ru").get(pk=copy.pk), ("Kurs (nusxa)", "Курс (копия)"))


class TeacherFormTests(Base):
    """Hammasi ruscha saytda: forma baribir ikkala ustunni alohida ko'rsatadi va saqlaydi."""

    def setUp(self):
        super().setUp()
        self.speak_russian()

    def test_topic(self):
        self.topic.title_ru = "Урок"
        self.topic.save()
        old = TopicFile.objects.create(topic=self.topic, file=SimpleUploadedFile("dars.pdf", b"1"))
        html = self.page(self.teacher, reverse("courses:topic_edit", args=[self.topic.pk]))
        self.assertInHTML('<input type="text" name="title" value="T1" maxlength="200" class="input" required id="id_title">', html)
        self.assertIn('data-lang="ru"', html)
        self.assertIn("data-lang-switch", html)
        self.post("topic_edit", self.topic.pk, title="Dars", title_ru="Урок 1", content="<p>a</p>", content_ru="<p>б</p>",
                  video_url_ru="https://youtu.be/abc", files_ru=[SimpleUploadedFile("urok.pdf", b"1")], remove_files=[old.pk])
        self.assertEqual(Topic.objects.values_list("title", "title_ru", "content", "content_ru", "video_url").get(pk=self.topic.pk),
                         ("Dars", "Урок 1", "<p>a</p>", "<p>б</p>", ""))
        self.assertEqual(list(self.topic.files.values_list("name", "language")), [("urok.pdf", "ru")])

    def test_course_with_extra_fields(self):
        FormFieldDef.objects.create(form=get_definition(), key="kimga", label="Kimga", field_type="textarea", order=90, show_on_page=True)
        self.post("course_edit", self.course.slug, title="Python", title_ru="Питон", description="<p>a</p>", description_ru="<p>б</p>",
                  x_kimga="hammaga", x_kimga_ru="для всех", is_published="on")
        course = Course.objects.get(pk=self.course.pk)
        self.assertEqual((original(course, "title"), course.title_ru, original(course, "description"), course.description_ru),
                         ("Python", "Питон", "<p>a</p>", "<p>б</p>"))
        self.assertEqual((course.extra_data["kimga"], course.extra_data_ru), ("hammaga", {"kimga": "для всех"}))
        self.assertIn("для всех", self.page(self.ru, course))
        html = self.page(self.uz, course)
        self.assertIn("hammaga", html)
        self.assertNotIn("для всех", html)
        # faqat boshqa maydon o'zgarsa, tavsiflar joyida qoladi
        self.post("course_edit", self.course.slug, title="Python 2", title_ru="Питон", description="<p>a</p>", description_ru="<p>б</p>",
                  x_kimga="hammaga", x_kimga_ru="для всех", is_published="on")
        self.assertEqual(Course.objects.values_list("title", "description", "description_ru").get(pk=course.pk), ("Python 2", "<p>a</p>", "<p>б</p>"))

    def test_new_course_address_comes_from_the_uzbek_name(self):
        self.post("course_create", title="Algoritmlar", title_ru="Алгоритмы", description="<p>a</p>")
        self.assertTrue(Course.objects.filter(slug="algoritmlar", title_ru="Алгоритмы").exists())

    def test_course_is_deleted_by_the_name_on_the_page(self):
        Course.objects.filter(pk=self.course.pk).update(title_ru="Курс")
        self.post("course_delete", self.course.slug, nom="курс")
        self.assertFalse(Course.objects.filter(pk=self.course.pk).exists())

    def test_question_and_choices(self):
        quiz = self.ctx.quiz1
        rows = {"choices-TOTAL_FORMS": 2, "choices-INITIAL_FORMS": 0, "choices-0-text": "<p>bir</p>", "choices-0-text_ru": "<p>один</p>",
                "choices-0-is_correct": "on", "choices-1-text": "<p>2</p>"}
        self.post("question_create", quiz.pk, app="assessments", text="<p>savol</p>", text_ru="<p>вопрос</p>", kind="single", points=1, **rows)
        q = Question.objects.get(text_ru="<p>вопрос</p>")
        self.assertEqual(original(q, "text"), "<p>savol</p>")
        self.assertEqual(list(q.choices.values_list("text", "text_ru")), [("<p>bir</p>", "<p>один</p>"), ("<p>2</p>", "")])
        form = self.client.get(reverse("assessments:question_edit", args=[q.pk])).context["form"]
        self.assertEqual((form["text"].value(), form["text_ru"].value()), ("<p>savol</p>", "<p>вопрос</p>"))

    def test_russian_choice_needs_the_uzbek_one(self):
        self.login(self.teacher)
        response = self.client.post(reverse("assessments:question_create", args=[self.ctx.quiz1.pk]), {
            "text": "s", "kind": "single", "points": 1, "choices-TOTAL_FORMS": 1, "choices-INITIAL_FORMS": 0, "choices-0-text_ru": "один", "choices-0-is_correct": "on"})
        self.assertIn("text", response.context["formset"].forms[0].errors)

    def test_assignment_quiz_module_and_open_question(self):
        rows = {"criteria-TOTAL_FORMS": 1, "criteria-INITIAL_FORMS": 0, "criteria-0-name": "Ishlashi", "criteria-0-name_ru": "Работает", "criteria-0-max_score": 100}
        self.login(self.teacher)
        url = reverse("assessments:assignment_create", args=[self.course.slug]) + f"?mavzu={self.topic.pk}"
        self.assertEqual(self.client.post(url, {**rows, "title": "Loyiha", "title_ru": "Проект", "description": "shart", "description_ru": "условие",
                                                "pass_score": 60, "due_unit": "day"}).status_code, 302)
        new = Assignment.objects.get(title_ru="Проект")
        self.assertEqual((original(new, "title"), new.criteria.values_list("name", "name_ru").get()), ("Loyiha", ("Ishlashi", "Работает")))
        self.post("quiz_edit", self.ctx.quiz1.pk, app="assessments", title="Test", title_ru="Тест", pass_score=60, max_attempts=1)
        self.assertEqual(Quiz.objects.values_list("title", "title_ru").get(pk=self.ctx.quiz1.pk), ("Test", "Тест"))
        self.post("module_edit", self.module.pk, title="Modul", title_ru="Модуль")
        self.post("open_question_create", self.topic.pk, app="assessments", text="savol", text_ru="вопрос", pass_score=60)
        html = self.page(self.ru, self.topic)
        for text in ("Проект", "условие", "Модуль", "вопрос"):
            self.assertIn(text, html)

    def test_competency(self):
        self.post("competencies", self.course.slug, name="Mantiq", name_ru="Логика")
        self.assertIn("Логика", self.page(self.teacher, reverse("courses:competencies", args=[self.course.slug])))

    def test_standard_achievement_stays_standard(self):
        a = self.course.achievements.get(code="first_step")
        url = reverse("gamification:achievement_edit", args=[a.pk])
        self.login(self.teacher)
        form = self.client.get(url).context["form"]
        data = {name: form[name].value() or "" for name in ("icon", "title", "title_ru", "description", "description_ru", "rule", "value")}
        self.assertTrue(data["title"] and data["title_ru"] and data["title"] != data["title_ru"])
        self.client.post(url, {**data, "is_active": "on"})
        self.assertEqual(Achievement.objects.values_list("title", "title_ru").get(pk=a.pk), ("", ""))
        self.client.post(url, {**data, "title": "Boshlanish", "title_ru": "Начало", "is_active": "on"})
        a.refresh_from_db()
        self.assertEqual((a.info["title"], original(a, "title")), ("Boshlanish", "Boshlanish"))
        with override("ru"):
            self.assertEqual(a.info["title"], "Начало")


class MissingRussianTests(Base):
    def rows(self):
        return [r for g in readiness.gaps(self.course) if g["title"] == "Rusçasi yozilmagan" for r in g["rows"]]

    def test_list(self):
        self.assertEqual(self.rows(), [])                 # bir tilli kurs bezovta qilinmaydi
        Topic.objects.filter(pk=self.topic.pk).update(title_ru="Урок", content_ru="текст")
        labels = [r["label"] for r in self.rows()]
        self.assertNotIn("T1", labels)
        self.assertIn("T2", labels)
        self.assertIn("Savol 1", labels)
        self.assertTrue(all("til=ru" in r["url"] for r in self.rows()))
        self.page(self.teacher, reverse("courses:course_check", args=[self.course.slug]))
