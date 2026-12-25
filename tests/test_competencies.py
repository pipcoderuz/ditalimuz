from django.urls import reverse

from courses.models import Competency, Course

from .helpers import BaseTest, mk_quiz, mk_user


class CompetencyEditTests(BaseTest):
    def setUp(self):
        self.teacher = mk_user("t1", "teacher")
        self.course = Course.objects.create(title="Kurs", slug="kurs", description="x", teacher=self.teacher, is_published=True)
        self.comp = Competency.objects.create(course=self.course, name="Algoritm")
        self.other = Competency.objects.create(course=self.course, name="Test yozish")
        self.url = reverse("courses:competency_edit", args=[self.comp.pk])
        self.list_url = reverse("courses:competencies", args=[self.course.slug])

    def test_teacher_renames_and_questions_stay_linked(self):
        _, items = mk_quiz(self.course, n=1, comps=[self.comp])
        self.login(self.teacher)
        self.assertContains(self.client.get(self.list_url), self.url)
        self.assertContains(self.client.get(self.url), 'value="Algoritm"')
        self.assertRedirects(self.client.post(self.url, {"name": "Algoritmlash"}), self.list_url)
        self.comp.refresh_from_db()
        self.assertEqual(self.comp.name, "Algoritmlash")
        items[0][0].refresh_from_db()
        self.assertEqual(items[0][0].competency_id, self.comp.pk)

    def test_duplicate_and_blank_names_rejected(self):
        self.login(self.teacher)
        self.assertContains(self.client.post(self.url, {"name": "Test yozish"}), "allaqachon bor")
        self.assertEqual(self.client.post(self.url, {"name": "  "}).status_code, 200)
        self.assertContains(self.client.post(self.list_url, {"name": "Algoritm"}), "allaqachon bor")
        self.comp.refresh_from_db()
        self.assertEqual(self.comp.name, "Algoritm")
        self.assertEqual(self.course.competencies.count(), 2)

    def test_same_name_can_be_saved_and_reused_in_other_course(self):
        course2 = Course.objects.create(title="Kurs 2", slug="kurs-2", description="x", teacher=self.teacher)
        Competency.objects.create(course=course2, name="Ma'lumotlar")
        self.login(self.teacher)
        for name in ("Algoritm", "Ma'lumotlar"):
            self.assertRedirects(self.client.post(self.url, {"name": name}), self.list_url)

    def test_only_course_managers_can_edit(self):
        for user in (mk_user("s1"), mk_user("t2", "teacher"), mk_user("t3", "teacher", approval="pending")):
            self.login(user)
            self.assertNotEqual(self.client.get(self.url).status_code, 200)
            self.client.post(self.url, {"name": "Buzildi"})
            self.comp.refresh_from_db()
            self.assertEqual(self.comp.name, "Algoritm")
        self.login(mk_user("adm", "admin"))
        self.client.post(self.url, {"name": "Admin nomi"})
        self.comp.refresh_from_db()
        self.assertEqual(self.comp.name, "Admin nomi")

    def test_renamed_competency_keeps_its_place(self):
        self.login(self.teacher)
        self.client.post(self.url, {"name": "Yangi nom"})
        self.assertEqual([c.pk for c in self.client.get(self.list_url).context["items"]], [self.comp.pk, self.other.pk])
