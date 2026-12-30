"""Darslar ichidan qidirish va shaxsiy eslatmalar."""
from django.urls import reverse

from accounts.models import PlatformSettings
from courses.models import Course, Enrollment, Module, Topic, TopicProgress
from study.models import LessonNote
from study.search import highlight, query_words, search

from .helpers import BaseTest, enroll, mk_user


class StudyTest(BaseTest):
    def setUp(self):
        self.teacher, self.student, self.other = mk_user("ustoz", "teacher"), mk_user("talaba"), mk_user("begona")
        self.course = Course.objects.create(title="Python", slug="python", description="d", teacher=self.teacher)
        self.module = Module.objects.create(course=self.course, title="Asoslar", order=1)
        self.t1 = self.topic("O'zgaruvchilar", "<p>Qiymat <strong>o‘zgaruvchi</strong>ga yoziladi &lt;b&gt;.</p>", 1)
        self.t2 = self.topic("Takrorlash", "<p>Bu yerda for sikli o'rganiladi.</p>", 2)
        enroll(self.course, self.student)

    def topic(self, title, content, order):
        return Topic.objects.create(module=self.module, title=title, content=content, order=order)

    def free(self):
        PlatformSettings.get()
        PlatformSettings.objects.update(progressive_learning=False)

    def rows(self, q, user=None, slug=""):
        return [r for g in search(user or self.student, q, slug)[0] for r in g["rows"]]


class SearchTests(StudyTest):
    def test_all_spellings_find_the_same_lesson(self):
        for q in ("o'zgaruvchi", "ozgaruvchi", "ÖZGARUVÇI", "o‘zgaruvchi", "o'zgaruvchilar"):
            self.assertEqual(len(self.rows(q)), 1, q)
        self.free()
        self.assertEqual(len(self.rows("sikllar")), 1)

    def test_every_word_must_match(self):
        self.assertEqual(len(self.rows("qiymat yoziladi")), 1)
        self.assertEqual(self.rows("qiymat sikli"), [])

    def test_locked_lesson_is_found_by_title_only(self):
        self.assertEqual(self.rows("sikli"), [])
        row = self.rows("takrorlash")[0]
        self.assertEqual((row["url"], row["snippet"]), ("", ""))
        self.assertTrue(row["reason"])
        TopicProgress.objects.create(student=self.student, topic=self.t1)
        self.assertIn("<mark>sikli</mark>", self.rows("sikli")[0]["snippet"])

    def test_only_own_open_published_courses(self):
        self.assertEqual(self.rows("qiymat", self.other), [])
        self.assertEqual(self.rows("qiymat", slug="boshqa"), [])
        row = Enrollment.objects.get(student=self.student)
        row.set_access("removed")
        self.assertEqual(self.rows("qiymat"), [])
        row.set_access("open")
        Course.objects.update(is_published=False)
        self.assertEqual(self.rows("qiymat"), [])

    def test_markup_is_not_searched_and_is_escaped(self):
        self.assertEqual(self.rows("strong"), [])
        self.assertIn("&lt;b&gt;", self.rows("qiymat")[0]["snippet"])
        self.assertEqual(highlight("<i>şox</i>", query_words("sho")), "&lt;i&gt;<mark>şo</mark>x&lt;/i&gt;")

    def test_page(self):
        self.login(self.student)
        url = reverse("study:search")
        self.assertContains(self.client.get(url, {"q": "qiymat"}), f"{self.t1.get_absolute_url()}#:~:text=Qiymat")
        for q in ("'", "a", "(", "yo'q narsa", "<script>"):
            self.assertNotContains(self.client.get(url, {"q": q, "kurs": "x"}), "<script>alert", msg_prefix=q)
        self.assertContains(self.client.get(self.t1.get_absolute_url()), f'action="{url}"')
        self.login(self.teacher)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertNotContains(self.client.get(self.t1.get_absolute_url()), f'action="{url}"')


class NoteTests(StudyTest):
    def save(self, topic, text, **kw):
        return self.client.post(reverse("study:note_save", args=[topic.pk]), {"text": text}, **kw)

    def test_save_change_and_delete(self):
        self.login(self.student)
        self.assertEqual(self.save(self.t1, "birinchi", headers={"X-Requested-With": "fetch"}).status_code, 200)
        self.assertRedirects(self.save(self.t1, "ikkinchi <b>"), f"{self.t1.get_absolute_url()}#eslatma", fetch_redirect_response=False)
        self.assertEqual(LessonNote.objects.get().text, "ikkinchi <b>")
        self.assertContains(self.client.get(self.t1.get_absolute_url()), "ikkinchi &lt;b&gt;</textarea>")
        self.assertContains(self.client.get(reverse("study:notes")), "ikkinchi &lt;b&gt;")
        self.save(self.t1, "  ")
        self.assertFalse(LessonNote.objects.exists())

    def test_too_long(self):
        self.login(self.student)
        resp = self.save(self.t1, "x" * 5001, headers={"X-Requested-With": "fetch"})
        self.assertEqual((resp.status_code, "5000" in resp.json()["error"]), (400, True))
        self.assertFalse(LessonNote.objects.exists())

    def test_locked_lesson_and_strangers(self):
        self.login(self.student)
        self.assertEqual(self.save(self.t2, "x").status_code, 403)
        self.login(self.other)
        self.assertEqual(self.save(self.t1, "x").status_code, 403)

    def test_only_the_author_sees_it(self):
        LessonNote.objects.create(student=self.student, topic=self.t1, text="maxfiy-gap")
        enroll(self.course, self.other)
        for user in (self.other, self.teacher):
            self.login(user)
            self.assertNotContains(self.client.get(self.t1.get_absolute_url()), "maxfiy-gap")
        self.login(self.other)
        self.assertNotContains(self.client.get(reverse("study:notes")), "maxfiy-gap")

    def test_note_stays_after_leaving_the_course(self):
        LessonNote.objects.create(student=self.student, topic=self.t1, text="o'zim uchun")
        Enrollment.objects.get(student=self.student).set_access("removed")
        self.login(self.student)
        resp = self.client.get(reverse("study:notes"), {"q": "özim"})
        self.assertContains(resp, "<mark>o&#x27;zim</mark> uchun")
        self.assertNotContains(resp, "#eslatma")
        self.save(self.t1, "")
        self.assertFalse(LessonNote.objects.exists())
