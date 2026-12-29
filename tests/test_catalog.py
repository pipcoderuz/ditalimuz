"""Ochiq katalog, sinov darsi, havola rasmi, sertifikat QR kodi va kurs haqida fikr."""
import importlib
import io

from django.apps import apps
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse
from PIL import Image

from community.models import Notification
from courses import share_image
from courses.duplicate import duplicate_course
from courses.models import Certificate, Course, CourseReview, Enrollment, TopicFile
from design import course_form as cf
from design.models import FormDefinition, FormFieldDef, NavItem, SiteTheme

from .helpers import BaseTest, enroll, full_course, mk_user


class CatalogBase(BaseTest):
    def setUp(self):
        self.teacher, self.s1 = mk_user("t1", "teacher"), mk_user("s1")
        self.ctx = full_course(self.teacher)
        self.course = self.ctx.course

    def set_trial(self, topic=None):
        self.course.trial_topic = topic or self.ctx.t2
        self.course.save()

    def get(self, url, **kw):
        return self.client.get(url, **kw)


class PublicPagesTests(CatalogBase):
    list_url = "/kurslar/"

    def test_guest_sees_only_published_courses(self):
        Course.objects.create(title="Yashirin", slug="yashirin", description="d", teacher=self.teacher, is_published=False)
        page = self.get(self.list_url)
        self.assertContains(page, self.course.get_absolute_url())
        self.assertNotContains(page, "Yashirin")
        self.assertContains(self.get("/"), 'href="/kurslar/"')                     # menyudagi «Kurslar» mehmonga ham chiqadi

    def test_guest_course_page_has_programme_but_no_inner_links(self):
        f = SimpleUploadedFile("reja.pdf", b"x")
        TopicFile.objects.create(topic=self.ctx.t1, file=f)
        page = self.get(self.course.get_absolute_url())
        for text in ("M1", "M2", "T1", "T3", self.teacher.display_name, "/accounts/register/?next=/kurslar/kurs/", "og:image"):
            self.assertContains(page, text)
        for text in (self.ctx.t1.get_absolute_url(), "reja", self.ctx.quiz1.title, self.ctx.a1.title, "course-nav"):
            self.assertNotContains(page, text)

    def test_attached_course_files_are_hidden_from_guest(self):
        FormFieldDef.objects.create(form=cf.get_definition(), label="Dastur", key="dastur", field_type="file", order=50)
        FormFieldDef.objects.create(form=cf.get_definition(), label="Davomiyligi", key="davomiyligi", field_type="text", order=51)
        self.course.extra_data = {"dastur": {"file": "courses/a.pdf", "name": "ichki.pdf"}, "davomiyligi": "3 oy"}
        self.course.save()
        page = self.get(self.course.get_absolute_url())
        self.assertContains(page, "3 oy")
        self.assertNotContains(page, "ichki.pdf")
        self.login(self.s1)
        self.assertContains(self.get(self.course.get_absolute_url()), "ichki.pdf")

    def test_draft_and_inner_pages_ask_to_log_in(self):
        for url in (self.ctx.t1.get_absolute_url(), self.ctx.quiz1.get_absolute_url(), reverse("gamification:leaderboard", args=["kurs"])):
            self.assertRedirects(self.get(url), f"/accounts/login/?next={url}")
        self.course.is_published = False
        self.course.save()
        self.assertRedirects(self.get(self.course.get_absolute_url()), "/accounts/login/?next=/kurslar/kurs/")
        self.assertEqual(self.get("/kurslar/kurs/rasm.jpg").status_code, 404)

    def test_filters(self):
        cf.get_definition()
        self.course.extra_data = {"yonalish": "Veb dasturlash", "daraja": "O'rta"}
        self.course.save()
        Course.objects.create(title="Boshqa kurs", slug="b", description="d", extra_data={"daraja": "Eski variant"})
        page = self.get(self.list_url)
        self.assertEqual([[o["value"] for o in f["options"]] for f in page.context["filters"]], [["Veb dasturlash"], ["O'rta", "Eski variant"]])
        found = lambda query: [c.slug for c in self.get(self.list_url, data=query).context["courses"]]
        self.assertEqual(found({"x_daraja": "O'rta"}), ["kurs"])
        self.assertEqual(found({"x_daraja": "Eski variant"}), ["b"])
        self.assertEqual(found({"x_daraja": "O'rta", "x_yonalish": "Veb dasturlash", "q": "yo'q"}), [])
        self.assertEqual(len(found({"x_daraja": "<script>"})), 2)                       # noma'lum qiymat filtr emas
        FormFieldDef.objects.filter(key="daraja").update(field_type="multiselect", choices_text="A\nB")
        Course.objects.filter(slug="b").update(extra_data={"daraja": ["A", "B"]})
        self.assertEqual(found({"x_daraja": "B"}), ["b"])
        FormFieldDef.objects.filter(key="daraja").update(in_catalog=False)
        self.assertEqual([f["name"] for f in self.get(self.list_url).context["filters"]], ["x_yonalish"])

    def test_registration_returns_to_the_course(self):
        data = {"username": "yangi", "first_name": "A", "last_name": "B", "email": "a@b.uz", "role": "student", "password1": "Str0ng-pass-77", "password2": "Str0ng-pass-77"}
        self.assertContains(self.get("/accounts/login/?next=/kurslar/kurs/"), "/accounts/register/?next=/kurslar/kurs/")
        self.assertRedirects(self.client.post("/accounts/register/?next=/kurslar/kurs/", data), "/kurslar/kurs/")
        self.client.logout()
        self.assertRedirects(self.client.post("/accounts/register/?next=https://evil.example/", {**data, "username": "yangi2", "email": "c@b.uz"}), "/")

    def test_search_engines(self):
        self.set_trial()
        Course.objects.create(title="Yashirin", slug="yashirin", description="d", is_published=False)
        page = self.get("/sitemap.xml")
        self.assertContains(page, "http://testserver/kurslar/kurs/")
        self.assertContains(page, self.ctx.t2.get_absolute_url())
        self.assertNotContains(page, "yashirin")
        self.assertContains(self.get("/robots.txt"), "Sitemap: http://testserver/sitemap.xml")


class TrialLessonTests(CatalogBase):
    def test_guest_opens_only_the_trial_topic(self):
        self.set_trial()
        TopicFile.objects.create(topic=self.ctx.t2, file=SimpleUploadedFile("konspekt.pdf", b"x"))
        page = self.get(self.ctx.t2.get_absolute_url())
        self.assertContains(page, "konspekt.pdf")
        self.assertContains(page, "/accounts/register/?next=/kurslar/kurs/")
        self.assertContains(self.get(self.course.get_absolute_url()), self.ctx.t2.get_absolute_url())
        self.assertEqual(self.get(self.ctx.t1.get_absolute_url()).status_code, 302)
        self.course.is_published = False
        self.course.save()
        self.assertEqual(self.get(self.ctx.t2.get_absolute_url()).status_code, 302)

    def test_student_without_access_reads_but_cannot_act(self):
        self.set_trial()
        self.login(self.s1)
        page = self.get(self.ctx.t2.get_absolute_url())
        self.assertTemplateUsed(page, "courses/trial_lesson.html")
        self.assertContains(page, reverse("courses:enroll", args=["kurs"]))
        self.assertContains(self.get(self.course.get_absolute_url()), self.ctx.t2.get_absolute_url())
        self.client.post(reverse("courses:topic_complete", args=[self.ctx.t2.pk]))
        self.assertFalse(self.s1.topic_progress.exists())
        self.assertFalse(self.s1.topic_openings.exists())                       # topshiriq muddati boshlanib ketmaydi
        row = enroll(self.course, self.s1)                                       # yozilgan, lekin kirish testi topshirilmagan
        page = self.get(self.ctx.t2.get_absolute_url())
        self.assertTemplateUsed(page, "courses/trial_lesson.html")
        self.assertNotContains(page, reverse("courses:enroll", args=["kurs"]))
        self.assertRedirects(self.get(self.ctx.t1.get_absolute_url()), self.course.get_absolute_url())
        row.set_access(Enrollment.Access.BLOCKED)
        self.assertNotContains(self.get(self.ctx.t2.get_absolute_url()), reverse("courses:enroll", args=["kurs"]))

    def test_teacher_chooses_trial_topic(self):
        url = reverse("courses:trial_topic", args=["kurs"])
        other = full_course(self.teacher, slug="ikki")
        self.login(self.teacher)
        self.client.post(url, {"mavzu": self.ctx.t1.pk})
        self.course.refresh_from_db()
        self.assertEqual(self.course.trial_topic, self.ctx.t1)
        self.assertRegex(self.get(reverse("courses:structure", args=["kurs"])).content.decode(), rf'value="{self.ctx.t1.pk}" selected')
        self.assertEqual(self.client.post(url, {"mavzu": other.t1.pk}).status_code, 404)        # boshqa kursning mavzusi
        self.client.post(url, {"mavzu": ""})
        self.course.refresh_from_db()
        self.assertIsNone(self.course.trial_topic)
        for user, code in ((mk_user("t2", "teacher"), 403), (self.s1, 403)):
            self.login(user)
            self.assertEqual(self.client.post(url, {"mavzu": self.ctx.t1.pk}).status_code, code)

    def test_copy_and_delete(self):
        self.set_trial()
        copy = duplicate_course(self.course, "nusxa")
        self.assertEqual((copy.trial_topic.title, copy.trial_topic.module.course), ("T2", copy))
        self.ctx.t2.delete()
        self.course.refresh_from_db()
        self.assertIsNone(self.course.trial_topic)


class ShareImageTests(CatalogBase):
    def size(self, body):
        with Image.open(io.BytesIO(body)) as img:
            return img.format, img.size

    def test_picture_and_its_version(self):
        page = self.get(self.course.get_absolute_url())
        url = page.context["share"]["image"]
        self.assertTrue(url.startswith("http://testserver/kurslar/kurs/rasm.jpg?v="))
        picture = self.get(url)
        self.assertEqual(self.size(picture.content), ("JPEG", (1200, 630)))
        self.course.title = "Yangi nom"
        self.course.save()
        self.assertNotEqual(self.get(self.course.get_absolute_url()).context["share"]["image"], url)

    def test_any_title_fits(self):
        palette = SiteTheme.get().palette()
        for title in ("", "🎓", "Ю" * 200, "Juda uzun kurs nomi " * 10, "Маълумотлар таҳлили ва сунъий интеллект асослари"):
            body = share_image.draw(title=title, site_name="di-talim.uz", palette=palette, tags=["A" * 90, "Daraja"], teacher="O‘qituvchi " * 9, cover="yoq.jpg")
            self.assertEqual(self.size(body), ("JPEG", (1200, 630)), title)


class CatalogFieldsMigrationTests(BaseTest):
    def run_it(self):
        importlib.import_module("design.migrations.0008_catalog").open_catalog(apps, None)

    def test_fields_are_added_once_and_own_fields_are_kept(self):
        self.run_it()
        self.assertFalse(FormDefinition.objects.filter(purpose="course").exists())          # forma hali yo'q: get_definition o'zi qo'shadi
        form = cf.get_definition()
        form.fields.filter(key="yonalish").delete()
        form.fields.filter(key="daraja").update(key="level", label="daraja", in_catalog=False, choices_text="1\n2")
        NavItem.objects.filter(route="courses:course_list").update(show_anonymous=False)
        self.run_it()
        self.run_it()
        self.assertEqual(sorted(f.key for f in cf.catalog_fields()), ["level", "yonalish"])
        self.assertEqual(form.fields.get(key="level").choices, ["1", "2"])
        self.assertTrue(NavItem.objects.get(route="courses:course_list").show_anonymous)
        same = {f["key"]: (f["label"], f["choices_text"]) for f in cf.CATALOG_FIELDS}
        self.assertEqual({k: (label, c) for k, label, c in importlib.import_module("design.migrations.0008_catalog").FIELDS}, same)


class CertificateTests(CatalogBase):
    def setUp(self):
        super().setUp()
        self.row = enroll(self.course, self.s1)
        self.row.status = Enrollment.Status.COMPLETED
        self.row.save()
        self.cert = Certificate.objects.create(enrollment=self.row, final_percent=90)

    def test_qr_and_check_mark(self):
        page = self.get(self.cert.get_absolute_url())
        self.assertContains(page, "<svg")
        self.assertContains(page, f"http://testserver{self.cert.get_absolute_url()}")
        self.assertContains(page, "Sertifikat haqiqiy")
        self.assertContains(page, 'content="noindex"')
        self.assertNotContains(page, 'name="rating"')
        self.login(self.s1)
        page = self.get(self.cert.get_absolute_url())
        self.assertNotContains(page, "Sertifikat haqiqiy")
        self.assertContains(page, 'name="rating"')


class ReviewTests(CatalogBase):
    def setUp(self):
        super().setUp()
        self.row = enroll(self.course, self.s1)
        self.url = reverse("courses:review", args=["kurs"])
        self.stats = reverse("analytics:course_analytics", args=["kurs"]) + "?bolim=fikrlar"
        self.login(self.s1)

    def finish(self, row=None):
        row = row or self.row
        row.status = Enrollment.Status.COMPLETED
        row.save()

    def test_only_after_finishing(self):
        self.assertNotContains(self.get(self.course.get_absolute_url()), 'name="rating"')
        self.client.post(self.url, {"rating": 5})
        self.assertFalse(CourseReview.objects.exists())
        self.finish()
        self.assertContains(self.get(self.course.get_absolute_url()), 'name="rating"')
        for bad in ({}, {"rating": 0}, {"rating": 6}, {"rating": 5, "comment": "a" * 1001}):
            self.client.post(self.url, bad)
        self.assertFalse(CourseReview.objects.exists())

    def test_saved_changed_and_seen_by_teacher(self):
        self.finish()
        self.client.post(self.url, {"rating": 4, "comment": "<b>Zo'r</b>"})
        self.client.post(self.url, {"rating": 5, "comment": "<b>Zo'r</b>"})
        self.assertEqual(CourseReview.objects.get().rating, 5)
        self.assertEqual(Notification.objects.filter(user=self.teacher, url=self.stats).count(), 1)
        self.login(self.teacher)
        page = self.get(self.stats)
        self.assertContains(page, "&lt;b&gt;Zo")
        self.assertEqual((page.context["r"]["average"], page.context["r"]["count"], page.context["r"]["finished"]), (5.0, 1, 1))
        self.assertContains(self.get(reverse("analytics:overview")), "★ 5")
        self.login(mk_user("t2", "teacher"))
        self.assertEqual(self.get(self.stats).status_code, 403)

    def test_group_teacher_sees_only_own_students(self):
        s2, other = mk_user("s2"), mk_user("t2", "teacher")
        row2 = enroll(self.course, s2)
        self.course.co_teachers.add(other)
        Course.objects.filter(pk=self.course.pk).update(groups_divided=True)
        group = self.course.groups.create(name="G")
        group.teachers.add(other)
        Enrollment.objects.filter(pk=row2.pk).update(group=group)
        for row, stars in ((self.row, 1), (row2, 5)):
            self.finish(Enrollment.objects.get(pk=row.pk))
            CourseReview.objects.create(enrollment=row, rating=stars)
        self.login(other)
        self.assertEqual([r.rating for r in self.get(self.stats).context["page"]], [5])
        self.login(self.teacher)
        self.assertEqual(len(self.get(self.stats).context["page"]), 2)

    def test_database_rejects_bad_rating(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            CourseReview.objects.create(enrollment=self.row, rating=9)

    def test_pages_in_russian(self):
        self.finish()
        self.client.post(reverse("design:set_language"), {"til": "ru"})
        self.assertContains(self.get(self.course.get_absolute_url()), "Отправить отзыв")
