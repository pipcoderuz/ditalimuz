"""Rasm yuklash (telefon suratlari), savol va variantlarda matn+kod+rasm, eski oddiy matnli yozuvlar."""
import importlib
import io

from django.apps import apps
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from accounts import richtext
from accounts.images import prepare_image
from accounts.models import PlatformSettings
from assessments.models import Choice, Question

from .helpers import BaseTest, enroll, full_course, mk_user, pass_pretest


def photo(fmt="JPEG", size=(400, 300), **kw):
    buf = io.BytesIO()
    Image.new("RGB", size, "red").save(buf, fmt, **kw)
    return SimpleUploadedFile("IMG_1.jpg", buf.getvalue(), "image/jpeg")


class PrepareImageTests(BaseTest):
    def opened(self, f, **kw):
        content, ext = prepare_image(f, **kw)
        return Image.open(content), ext

    def test_phone_mpo_photo_is_accepted_as_jpeg(self):
        f = photo("MPO", save_all=True, append_images=[Image.new("RGB", (40, 30), "blue")])
        self.assertEqual(Image.open(f).format, "MPO")
        img, ext = self.opened(f)
        self.assertEqual((img.format, ext), ("JPEG", ".jpg"))

    def test_rotated_by_exif_and_metadata_dropped(self):
        exif = Image.Exif()
        exif[0x0112] = 6
        exif[0x010F] = "Telefon"
        img, _ = self.opened(photo(exif=exif))
        self.assertEqual(img.size, (300, 400))
        self.assertFalse(dict(img.getexif()))

    def test_large_image_shrinks_and_transparency_survives(self):
        img, _ = self.opened(photo(size=(3000, 1500)))
        self.assertEqual(img.size, (2000, 1000))
        buf = io.BytesIO()
        Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(buf, "PNG")
        img, _ = self.opened(SimpleUploadedFile("a.png", buf.getvalue()))
        self.assertEqual(img.mode, "RGBA")

    def test_animated_gif_keeps_frames(self):
        f = photo("GIF", save_all=True, append_images=[Image.new("RGB", (400, 300), "blue")])
        img, ext = self.opened(f)
        self.assertEqual((img.n_frames, ext), (2, ".gif"))

    def test_truncated_file_gives_clear_error(self):
        self.login(mk_user("s1"))
        whole = photo(size=(900, 900)).read()
        resp = self.client.post(reverse("accounts:upload_image"), {"image": SimpleUploadedFile("a.jpg", whole[: len(whole) // 2])})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("buzilgan", resp.json()["error"])

    def test_avatar_from_phone_is_resized(self):
        user = mk_user("s1")
        self.login(user)
        data = {"first_name": "A", "last_name": "B", "email": "a@t.uz", "avatar": photo(size=(3000, 3000))}
        self.assertEqual(self.client.post(reverse("accounts:profile"), data).status_code, 302)
        user.refresh_from_db()
        self.assertEqual(Image.open(user.avatar).size, (512, 512))


class RichQuestionTests(BaseTest):
    def setUp(self):
        self.teacher, self.s1 = mk_user("t1", "teacher"), mk_user("s1")
        self.ctx = full_course(self.teacher)
        self.quiz = self.ctx.quiz1

    def payload(self, text, choices, **kw):
        data = {"text": text, "kind": "single", "points": 1, "explanation": "", "choices-TOTAL_FORMS": len(choices),
                "choices-INITIAL_FORMS": 0, "choices-MIN_NUM_FORMS": 0, "choices-MAX_NUM_FORMS": 1000}
        for i, c in enumerate(choices):
            data[f"choices-{i}-text"] = c
        return {**data, "choices-0-is_correct": "on", **kw}

    def create(self, *args, **kw):
        self.login(self.teacher)
        return self.client.post(reverse("assessments:question_create", args=[self.quiz.pk]), self.payload(*args, **kw))

    def test_text_code_and_image_in_question_and_choices(self):
        body = ('<p>Savol?</p><div data-cols="2"><div data-col="1"><pre><code class="language-python">def f(): pass</code></pre></div>'
                '<div data-col="1"><img src="/media/a.png" data-width="50" data-frame="1"></div></div><p></p>')
        long_choice = "<p>" + "uzun " * 100 + "</p>"
        resp = self.create(body, ['<pre><code class="language-python">print(1)</code></pre>', '<img src="/media/b.png">', long_choice, ""])
        self.assertRedirects(resp, self.quiz.get_absolute_url())
        q = self.quiz.questions.last()
        self.assertEqual(q.choices.count(), 3)
        self.assertFalse(q.text.endswith("<p></p>"))
        settings = PlatformSettings.get()
        settings.progressive_learning = False
        settings.save()
        enroll(self.ctx.course, self.s1)
        pass_pretest(self.ctx, self.s1)
        self.login(self.s1)
        page = self.client.get(reverse("assessments:quiz_take", args=[self.quiz.pk]))
        for part in ('data-cols="2"', 'src="/media/a.png"', 'data-width="50"', 'src="/media/b.png"', '<span class="k">def</span>'):
            self.assertContains(page, part)

    def test_dangerous_html_removed_from_question_and_choice(self):
        self.create('<p onclick="x()">S<script>alert(1)</script></p>', ['<p>a</p><img src="x" onerror="y()">', "<p>b</p>"])
        q = self.quiz.questions.last()
        stored = q.text + "".join(q.choices.values_list("text", flat=True))
        for bad in ("script", "onclick", "onerror"):
            self.assertNotIn(bad, stored)

    def test_blank_editor_is_not_a_question(self):
        before = self.quiz.questions.count()
        self.assertContains(self.create("<p></p>", ["<p>a</p>", "<p>b</p>"]), "field-error")
        self.assertEqual(self.quiz.questions.count(), before)

    def test_old_separate_code_moves_into_editor_once(self):
        q = Question.objects.create(quiz=self.quiz, text="Natija?\nAyting", code_snippet="if a < b:\n    pass", code_language="python")
        good = Choice.objects.create(question=q, text="1", is_correct=True)
        bad = Choice.objects.create(question=q, text="2")
        self.assertIn("a &lt; b", q.body)
        self.login(self.teacher)
        url = reverse("assessments:question_edit", args=[q.pk])
        form = self.client.get(url).context["form"]
        self.assertEqual(form["text"].value(), q.body)
        self.client.post(url, self.payload(form["text"].value(), ["<p>1</p>", "<p>2</p>"], **{
            "choices-INITIAL_FORMS": 2, "choices-0-id": good.pk, "choices-1-id": bad.pk}))
        q.refresh_from_db()
        self.assertEqual(q.code_snippet, "")
        self.assertEqual(q.body.count("<pre>"), 1)

    def test_migration_keeps_tags_written_as_plain_text(self):
        q = Question.objects.create(quiz=self.quiz, text="<p> tegi nima qiladi?")
        same = Question.objects.create(quiz=self.quiz, text="a < b bo'lsa?")
        importlib.import_module("assessments.migrations.0003_rich_content").escape_plain_text(apps, None)
        q.refresh_from_db()
        same.refresh_from_db()
        self.assertIn("&lt;p&gt; tegi", richtext.render_rich(q.text))
        self.assertEqual(same.text, "a < b bo'lsa?")

    def test_unknown_data_values_removed(self):
        html = richtext.clean_html('<div data-box="info">a</div><div data-box="x">b</div><span data-color="url(1)">c</span><img src="/a.png" data-width="999">')
        self.assertIn('data-box="info"', html)
        for bad in ('"x"', "url(1)", "999"):
            self.assertNotIn(bad, html)
