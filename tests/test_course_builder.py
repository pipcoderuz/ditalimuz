"""Admin sozlaydigan kurs formasi, kurs tuzilishi, nusxa olish va xavfsiz o'chirish."""
import json
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from community.models import Notification
from courses.models import Course, Module, Topic
from design import course_form as cf
from design.models import FormDefinition, FormFieldDef

from .helpers import BaseTest, enroll, full_course, mk_user, pass_pretest
from .test_design import png

T = FormFieldDef.Type


class CourseFormBase(BaseTest):
    def setUp(self):
        self.admin, self.teacher, self.s1 = mk_user("boss", "admin"), mk_user("t1", "teacher"), mk_user("s1")
        self.login(self.teacher)

    def add(self, label, field_type="text", **kw):
        form = cf.get_definition()
        return FormFieldDef.objects.create(form=form, label=label, key=cf.new_key(form, label), field_type=field_type, order=cf.next_order(form), **kw)

    def create(self, **data):
        resp = self.client.post(reverse("courses:course_create"), {"title": "Kurs", "description": "<p>d</p>", "is_published": "on", **data})
        self.assertEqual(resp.status_code, 302, resp.context and resp.context["form"].errors)
        return Course.objects.latest("pk")

    def edit(self, course, **data):
        base = {"title": course.title, "description": course.description, "is_published": "on"}
        resp = self.client.post(reverse("courses:course_edit", args=[course.slug]), {**base, **data})
        self.assertEqual(resp.status_code, 302, resp.context and resp.context["form"].errors)
        course.refresh_from_db()
        return course

    def retype(self, fd, field_type, **kw):
        FormFieldDef.objects.filter(pk=fd.pk).update(field_type=field_type, **kw)


class DynamicCourseFieldTests(CourseFormBase):
    def test_every_type_is_saved_and_shown(self):
        self.add("Matn")
        self.add("Uzun", T.TEXTAREA)
        self.add("Narx", T.NUMBER)
        self.add("Sayt", T.URL)
        self.add("Sana", T.DATE)
        self.add("Bosqich", T.SELECT, choices_text="Oson\nQiyin")
        self.add("Tillar", T.MULTISELECT, choices_text="Python\nJS\nGo")
        self.add("Bepul", T.CHECKBOX)
        self.add("Dastur", T.RICHTEXT)
        self.add("Muqova", T.IMAGE)
        self.add("Reja", T.FILE)
        self.add("Yashirin", show_on_page=False)
        self.add("Bo'lim", T.HEADING)
        c = self.create(x_matn="Salom", x_uzun="a\r\n<b>", x_narx="150000", x_sayt="https://a.uz", x_sana="2027-01-05", x_bosqich="Qiyin",
                        x_tillar=["Python", "Go"], x_bepul="on", x_dastur="<p><strong>Reja</strong></p><script>x</script>", x_yashirin="sir",
                        x_muqova=SimpleUploadedFile("m.png", png(), "image/png"), x_reja=SimpleUploadedFile("reja.pdf", b"%PDF"))
        self.assertEqual(c.extra_data["narx"], 150000)
        self.assertEqual(c.extra_data["tillar"], ["Python", "Go"])
        self.assertNotIn("script", c.extra_data["dastur"])
        page = self.client.get(c.get_absolute_url())
        for text in ("Salom", "&lt;b&gt;", "150000", "https://a.uz", "05.01.2027", "Qiyin", "Go", "✓ Bepul", "<strong>Reja</strong>", "reja.pdf"):
            self.assertContains(page, text)
        self.assertNotContains(page, "sir<")
        self.assertContains(self.client.get(reverse("courses:course_edit", args=[c.slug])), "Bölim")

    def test_removed_field_keeps_data_and_returns(self):
        fd = self.add("Narx", T.NUMBER)
        c = self.create(x_narx="5")
        self.login(self.admin)
        self.client.post(reverse("design:course_field_remove", args=[fd.pk]))
        self.assertNotContains(self.client.get(reverse("courses:course_create")), "x_narx")
        self.edit(c, title="Yangi nom")
        self.assertEqual(c.extra_data, {"narx": 5.0})
        self.client.post(reverse("design:course_field_delete", args=[fd.pk]))          # ma'lumoti bor: butunlay o'chmaydi
        self.client.post(reverse("design:course_field_restore", args=[fd.pk]))
        self.assertContains(self.client.get(c.get_absolute_url()), "Narx")

    def test_type_change_never_overwrites_untouched_value(self):
        fd = self.add("Izoh", T.RICHTEXT)
        rich = "<p>Bir</p><p><strong>Ikki</strong></p>"
        c = self.create(x_izoh=rich)
        for new_type in (T.NUMBER, T.DATE, T.CHECKBOX, T.IMAGE, T.TEXTAREA, T.TEXT, T.SELECT, T.MULTISELECT):
            self.retype(fd, new_type, choices_text="A\nB")
            form = self.client.get(reverse("courses:course_edit", args=[c.slug])).context["form"]
            shown = form["x_izoh"].value()
            data = {} if shown in (None, False) else {"x_izoh": shown.replace("\n", "\r\n") if isinstance(shown, str) else shown}
            self.edit(c, **data)
            self.assertEqual(c.extra_data["izoh"], rich, new_type)
            self.assertEqual(self.client.get(c.get_absolute_url()).status_code, 200)

    def test_builtin_description_type_change_keeps_formatting(self):
        c = self.create(description="<p>Bir</p><p><strong>Ikki</strong></p>")
        original = c.description
        fd = cf.get_definition().fields.get(key="description")
        self.retype(fd, T.TEXTAREA)
        self.edit(c, description="Bir\r\n\r\nIkki")
        self.assertEqual(c.description, original)
        self.edit(c, description="Boshqa\r\n\r\nIkki")
        self.assertIn("Boshqa", c.description)

    def test_removed_option_stays_selected(self):
        fd = self.add("Bosqich", T.SELECT, choices_text="Oson\nQiyin")
        c = self.create(x_bosqich="Oson")
        self.retype(fd, T.SELECT, choices_text="Qiyin")
        self.assertContains(self.client.get(reverse("courses:course_edit", args=[c.slug])), "Oson (eski variant)")
        self.edit(c, x_bosqich="Oson")
        self.assertEqual(c.extra_data["bosqich"], "Oson")

    def test_value_can_be_cleared(self):
        self.add("Izoh")
        self.add("Bepul", T.CHECKBOX)
        c = self.create(x_izoh="a", x_bepul="on")
        self.edit(c, x_izoh="")
        self.assertEqual(c.extra_data, {"bepul": False})

    def test_file_kept_on_edit_replaced_and_cleared(self):
        self.add("Reja", T.FILE)
        c = self.create(x_reja=SimpleUploadedFile("a.pdf", b"1"))
        first = c.extra_data["reja"]
        self.edit(c)
        self.assertEqual(c.extra_data["reja"], first)
        self.edit(c, x_reja=SimpleUploadedFile("b.pdf", b"2"))
        self.assertEqual(c.extra_data["reja"]["name"], "b.pdf")
        self.edit(c, **{"x_reja-clear": "on"})
        self.assertEqual(c.extra_data, {})

    def test_dangerous_files_and_links_rejected(self):
        self.add("Reja", T.FILE)
        self.add("Sayt", T.URL)
        for bad in ({"x_reja": SimpleUploadedFile("a.html", b"<script>")}, {"x_reja": SimpleUploadedFile("a.svg", b"<svg>")}, {"x_sayt": "javascript:alert(1)"}):
            resp = self.client.post(reverse("courses:course_create"), {"title": "K", "description": "d", **bad})
            self.assertEqual(resp.status_code, 200)
        self.assertFalse(Course.objects.exists())

    def test_text_retyped_to_link_is_not_a_javascript_link(self):
        fd = self.add("Sayt")
        c = self.create(x_sayt="javascript:alert(1)")
        self.retype(fd, T.URL)
        self.assertNotContains(self.client.get(c.get_absolute_url()), 'href="javascript:')

    def test_required_and_hidden_builtins(self):
        self.add("Narx", T.NUMBER, required=True)
        resp = self.client.post(reverse("courses:course_create"), {"title": "K", "description": "d"})
        self.assertContains(resp, "Saqlanmadi")
        cf.get_definition().fields.filter(key__in=["description", "is_published", "start_date"]).update(is_active=False)
        c = self.create(x_narx="1")
        self.assertEqual((c.description, c.is_published, c.start_date), ("", False, None))     # yangi kurs doim qoralama
        self.assertEqual(self.client.get(c.get_absolute_url()).status_code, 200)

    def test_only_admin_sees_and_sets_teacher(self):
        c = self.create(teacher=str(self.admin.pk))
        self.assertEqual(c.teacher, self.teacher)
        self.login(self.admin)
        self.assertEqual(self.create(teacher=str(self.teacher.pk)).teacher, self.teacher)
        self.assertEqual(self.create().teacher, self.admin)

    def test_slug_fits_column_and_avoids_reserved_pages(self):
        self.assertLessEqual(len(self.create(title="uzun nom " * 20).slug), 50)
        self.assertEqual(self.create(title="Yangi").slug, "yangi-2")


class FormBuilderPageTests(CourseFormBase):
    def setUp(self):
        super().setUp()
        self.login(self.admin)
        self.url = reverse("design:course_form")

    def field(self, key):
        return cf.get_definition().fields.get(key=key)

    def test_admin_only(self):
        fd = self.field("description")
        for user in (self.teacher, self.s1):
            self.login(user)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            for name in ("edit", "remove", "restore", "delete"):
                self.assertEqual(self.client.post(reverse(f"design:course_field_{name}", args=[fd.pk])).status_code, 403)
            self.assertEqual(self.client.post(reverse("design:course_field_order")).status_code, 403)

    def test_add_edit_order(self):
        self.client.post(self.url, {"new-label": "Daraja", "new-field_type": "select", "new-choices_text": "A\nB", "new-required": "on"})
        self.client.post(self.url, {"new-label": "Daraja", "new-field_type": "text"})
        self.client.post(self.url, {"new-label": "Дарс", "new-field_type": "text"})
        fd = self.field("daraja")
        self.assertTrue(self.field("daraja-2") and self.field("maydon"))
        self.client.post(reverse("design:course_field_edit", args=[fd.pk]), {f"f{fd.pk}-label": "Murakkablik", f"f{fd.pk}-field_type": "text"})
        fd.refresh_from_db()
        self.assertEqual((fd.label, fd.key, fd.field_type, fd.required), ("Murakkablik", "daraja", "text", False))
        ids = [f.pk for f in cf.active_fields()][::-1]
        order = lambda ids: self.client.post(reverse("design:course_field_order"), json.dumps({"ids": ids}), content_type="application/json").status_code
        self.assertEqual(order(ids), 200)
        self.assertEqual([f.pk for f in cf.active_fields()], ids)
        self.assertEqual((order(ids[1:]), order("x"), order([None])), (409, 400, 400))

    def test_choices_required_for_select(self):
        self.assertContains(self.client.post(self.url, {"new-label": "D", "new-field_type": "select"}), "Kamida bitta variant")

    def test_title_locked_and_builtin_types_limited(self):
        title, desc, date = self.field("title"), self.field("description"), self.field("start_date")
        self.client.post(reverse("design:course_field_remove", args=[title.pk]))
        self.client.post(reverse("design:course_field_edit", args=[title.pk]), {f"f{title.pk}-label": "Kurs nomi", f"f{title.pk}-field_type": "file"})
        title.refresh_from_db()
        self.assertEqual((title.is_active, title.field_type, title.label, title.required), (True, "text", "Kurs nomi", True))
        self.assertContains(self.client.post(reverse("design:course_field_edit", args=[desc.pk]), {f"f{desc.pk}-label": "T", f"f{desc.pk}-field_type": "date"}), "field-error")
        self.client.post(reverse("design:course_field_remove", args=[date.pk]))
        self.client.post(reverse("design:course_field_delete", args=[date.pk]))
        self.assertTrue(FormFieldDef.objects.filter(pk=date.pk, is_active=False).exists())

    def test_unused_removed_field_can_be_deleted(self):
        fd = self.add("Xato")
        self.client.post(reverse("design:course_field_delete", args=[fd.pk]))
        self.assertTrue(FormFieldDef.objects.filter(pk=fd.pk).exists())
        self.client.post(reverse("design:course_field_remove", args=[fd.pk]))
        self.client.post(reverse("design:course_field_delete", args=[fd.pk]))
        self.assertFalse(FormFieldDef.objects.filter(pk=fd.pk).exists())

    def test_unfold_forms_hide_course_form(self):
        definition = cf.get_definition()
        self.assertNotContains(self.client.get(reverse("admin:design_formdefinition_changelist")), f"formdefinition/{definition.pk}/change")
        self.assertEqual(self.client.get(reverse("admin:design_formdefinition_change", args=[definition.pk])).status_code, 302)
        page = self.client.get(reverse("admin:design_formdefinition_add"))
        self.assertNotContains(page, 'value="heading"')
        self.assertNotContains(page, 'value="course"')
        self.assertEqual(FormDefinition.objects.filter(purpose="course").count(), 1)


class StructureTests(CourseFormBase):
    def setUp(self):
        super().setUp()
        self.ctx = full_course(self.teacher)
        self.url = reverse("courses:structure", args=[self.ctx.course.slug])

    def order(self, modules):
        return self.client.post(reverse("courses:structure_order", args=[self.ctx.course.slug]), json.dumps({"modules": modules}), content_type="application/json")

    def test_page_lists_everything(self):
        page = self.client.get(self.url)
        for text in ("M1", "M2", "T1", "T3", self.ctx.quiz1.title, self.ctx.a1.title, self.ctx.pre.title, self.ctx.final.title):
            self.assertContains(page, text)

    def test_quick_add(self):
        enroll(self.ctx.course, self.s1)
        self.client.post(reverse("courses:module_quick", args=[self.ctx.course.slug]), {"title": "  M3 "})
        m3 = self.ctx.course.modules.get(title="M3")
        self.assertEqual(m3.order, 3)
        self.client.post(reverse("courses:topic_quick", args=[m3.pk]), {"title": "Dars"})
        self.client.post(reverse("courses:topic_quick", args=[m3.pk]), {"title": " "})
        self.client.post(reverse("courses:topic_quick", args=[m3.pk]), {"title": "x" * 201})
        self.assertEqual(m3.topics.get().title, "Dars")
        self.assertTrue(m3.topics.get().is_draft)                                       # nashr qilinmaguncha talaba ko'rmaydi, xabar ham olmaydi
        self.assertFalse(Notification.objects.filter(user=self.s1, text__contains="«Dars»").exists())
        self.assertContains(self.client.get(self.url), "matni yöq")

    def test_reorder_and_move_between_modules(self):
        c = self.ctx
        resp = self.order([{"id": c.m2.pk, "topics": [c.t2.pk, c.t3.pk]}, {"id": c.m1.pk, "topics": [c.t1.pk]}])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([m.pk for m in c.course.modules.all()], [c.m2.pk, c.m1.pk])
        self.assertEqual([t.pk for t in c.m2.topics.all()], [c.t2.pk, c.t3.pk])

    def test_stale_foreign_or_broken_order_changes_nothing(self):
        c, other = self.ctx, full_course(self.teacher, slug="boshqa")
        good = [{"id": c.m1.pk, "topics": [c.t1.pk, c.t2.pk]}, {"id": c.m2.pk, "topics": [c.t3.pk]}]
        for bad in (good[:1], good + [{"id": other.m1.pk, "topics": []}], [good[0], {"id": c.m2.pk, "topics": [other.t1.pk]}],
                    [good[0], {"id": c.m2.pk, "topics": [c.t3.pk, c.t3.pk]}]):
            self.assertEqual(self.order(bad).status_code, 409)
        self.assertEqual(self.order("x").status_code, 400)
        self.assertEqual(Topic.objects.get(pk=c.t3.pk).module_id, c.m2.pk)

    def test_only_owner_or_admin(self):
        c = self.ctx
        posts = [reverse(f"courses:{n}", args=[c.course.slug]) for n in ("structure_order", "module_quick", "course_publish", "course_duplicate", "course_delete")]
        posts += [reverse("courses:topic_quick", args=[c.m1.pk]), reverse("courses:module_delete", args=[c.m1.pk]), reverse("courses:topic_delete", args=[c.t1.pk])]
        for user in (mk_user("t2", "teacher"), self.s1):
            self.login(user)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            for url in posts:
                self.assertEqual(self.client.post(url, {"title": "x"}).status_code, 403, url)
        self.assertEqual((Course.objects.count(), Module.objects.count(), Topic.objects.count()), (1, 2, 3))

    def test_return_to_structure_after_edit_but_not_to_other_sites(self):
        url = reverse("courses:topic_edit", args=[self.ctx.t1.pk])
        self.assertRedirects(self.client.post(f"{url}?next={self.url}", {"title": "T", "content": ""}), self.url)
        self.assertRedirects(self.client.post(f"{url}?next=https://evil.uz/", {"title": "T", "content": ""}), self.ctx.t1.get_absolute_url())

    def test_publish_toggle(self):
        url = reverse("courses:course_publish", args=[self.ctx.course.slug])
        for value, expected in (("yopiq", False), ("ochiq", True)):
            self.client.post(url, {"holat": value})
            self.assertEqual(Course.objects.get().is_published, expected)

    def test_new_topic_in_draft_does_not_notify(self):
        enroll(self.ctx.course, self.s1)
        Course.objects.update(is_published=False)
        self.client.post(reverse("courses:topic_quick", args=[self.ctx.m1.pk]), {"title": "Dars"})
        self.assertFalse(Notification.objects.filter(user=self.s1).exists())


class DuplicateDeleteTests(CourseFormBase):
    def setUp(self):
        super().setUp()
        self.ctx = full_course(self.teacher)

    def test_duplicate_copies_content_not_students(self):
        src = self.ctx.course
        src.extra_data = {"narx": 5}
        src.save()
        enroll(src, self.s1)
        pass_pretest(self.ctx, self.s1)
        self.client.post(reverse("courses:course_duplicate", args=[src.slug]))
        copy = Course.objects.exclude(pk=src.pk).get()
        self.assertEqual((copy.title, copy.is_published, copy.start_date, copy.extra_data, copy.teacher), ("Kurs (nusxa)", False, None, {"narx": 5}, self.teacher))
        self.assertEqual([(m.title, [t.title for t in m.topics.all()]) for m in copy.modules.all()], [("M1", ["T1", "T2"]), ("M2", ["T3"])])
        self.assertEqual((copy.quizzes.count(), copy.assignments.count(), copy.enrollments.count()), (2, 2, 0))
        pre = copy.pretest
        self.assertEqual((pre.questions.count(), pre.attempts.count()), (4, 0))
        self.assertEqual({q.competency.course_id for q in pre.questions.all()}, {copy.pk})
        self.assertEqual([c.is_correct for c in pre.questions.first().choices.all()], [True, False])
        self.assertEqual(copy.final_assignment.criteria.count(), 3)
        self.assertEqual(copy.quizzes.get(kind="module").module.course_id, copy.pk)
        self.assertEqual(src.modules.count(), 2)

    def test_delete_shows_impact_and_needs_name_when_students_exist(self):
        enroll(self.ctx.course, self.s1)
        pass_pretest(self.ctx, self.s1)
        url = reverse("courses:course_delete", args=[self.ctx.course.slug])
        page = self.client.get(url)
        for text in ("2 ta modul", "3 ta mavzu", "1 ta yozilgan talaba", "1 ta test natijasi"):
            self.assertContains(page, text)
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertTrue(Course.objects.exists())
        self.client.post(url, {"nom": " kurs "})
        self.assertFalse(Course.objects.exists())

    def test_delete_without_students_module_and_topic(self):
        self.assertContains(self.client.get(reverse("courses:module_delete", args=[self.ctx.m1.pk])), "2 ta mavzu")
        self.assertEqual(self.client.get(reverse("courses:topic_delete", args=[self.ctx.t1.pk])).status_code, 200)
        self.assertEqual(Topic.objects.count(), 3)
        self.client.post(reverse("courses:topic_delete", args=[self.ctx.t1.pk]))
        self.client.post(reverse("courses:module_delete", args=[self.ctx.m1.pk]))
        self.assertEqual(Topic.objects.count(), 1)
        self.client.post(reverse("courses:course_delete", args=[self.ctx.course.slug]))
        self.assertFalse(Course.objects.exists())

    def test_dates_still_validated(self):
        today = timezone.localdate()
        resp = self.client.post(reverse("courses:course_edit", args=[self.ctx.course.slug]), {
            "title": "K", "description": "d", "start_date": today, "end_date": today - timedelta(days=1)})
        self.assertContains(resp, "Tugaş sanasi")
