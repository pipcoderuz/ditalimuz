"""Maxfiylik matni, ro'yxatdan o'tishdagi rozilik va hisobni o'chirish so'rovi."""
from django.core import mail
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from assessments.models import Submission
from community.models import Notification
from courses.models import Course
from design.models import FormDefinition, FormSubmission
from privacy.draft import RU, UZ
from privacy.forms import blanks
from privacy.models import Consent, DeletionRequest, Policy

from .helpers import PW, BaseTest, mk_assignment, mk_user


def publish(uz="<p>Matn</p>", ru="<p>Текст</p>"):
    return Policy.objects.create(text_uz=uz, text_ru=ru, published_at=timezone.now())


class PolicyTests(BaseTest):
    def setUp(self):
        self.admin, self.page, self.edit = mk_user("boss", "admin"), reverse("privacy:policy"), reverse("privacy:policy_edit")

    def test_draft_is_hidden_until_published(self):
        self.assertEqual(self.client.get(self.page).status_code, 404)
        self.assertNotContains(self.client.get("/"), self.page)
        self.assertNotContains(self.client.get(reverse("accounts:register")), 'name="consent"')
        self.login(self.admin)
        self.assertContains(self.client.get(self.page), "[taşkilot")

    def test_both_drafts_have_the_same_blanks(self):
        self.assertEqual(len(blanks(UZ)), len(blanks(RU)))
        self.assertGreater(len(blanks(UZ)), 3)

    def test_blanks_block_publishing(self):
        self.login(self.admin)
        self.client.post(self.edit, {"text_uz": "<p>[tashkilot nomi]</p>", "text_ru": "<p>да</p>", "publish": "1"})
        self.assertIsNone(Policy.current())
        self.client.post(self.edit, {"text_uz": "<p>Tayyor</p>", "text_ru": "<p>Готово</p>", "publish": "1"})
        self.assertEqual((Policy.objects.count(), Policy.current().published_by), (1, self.admin))
        self.client.logout()
        self.assertContains(self.client.get(self.page), "Tayyor")
        self.assertContains(self.client.get("/"), self.page)

    def test_new_version_does_not_change_the_accepted_one(self):
        old = publish()
        self.login(self.admin)
        self.client.post(self.edit, {"text_uz": "<p>Yangi</p>", "text_ru": "<p>Новый</p>"})
        self.client.logout()
        self.assertNotContains(self.client.get(self.page), "Yangi")
        self.login(self.admin)
        self.assertContains(self.client.get(self.page, {"qoralama": 1}), "Yangi")
        self.client.post(self.edit, {"text_uz": "<p>Yangi</p>", "text_ru": "<p>Новый</p>", "publish": "1"})
        old.refresh_from_db()
        self.assertEqual((old.text_uz, Policy.current().text_uz, Policy.objects.count()), ("<p>Matn</p>", "<p>Yangi</p>", 2))

    def test_consent_at_sign_up(self):
        policy, url = publish(), reverse("accounts:register")
        data = {"role": "student", "username": "yangi", "first_name": "A", "last_name": "B", "email": "y@t.uz", "password1": PW, "password2": PW}
        self.assertContains(self.client.get(url), f'<a class="link" href="{self.page}" target="_blank"')
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertFalse(User.objects.filter(username="yangi").exists())
        self.client.post(url, {**data, "consent": "on"})
        self.assertEqual(Consent.objects.get().policy, policy)
        self.assertEqual(Consent.objects.get().user.username, "yangi")


class DeletionTests(BaseTest):
    def setUp(self):
        self.admin, self.student, self.teacher = mk_user("boss", "admin"), mk_user("talaba"), mk_user("ustoz", "teacher")
        self.url = reverse("privacy:delete_account")

    def ask(self, user, **data):
        self.login(user)
        return self.client.post(self.url, {"password": PW, "reason": "ketyapman", **data})

    def act(self, action, **data):
        self.login(self.admin)
        row = DeletionRequest.objects.latest("pk")
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("privacy:request_action", args=[row.pk, action]), data)

    def test_request_needs_the_password(self):
        self.assertContains(self.ask(self.student, password="xato"), "Parol notöğri")
        self.assertFalse(DeletionRequest.objects.exists())

    def test_request_once_and_cancel(self):
        self.ask(self.student)
        self.ask(self.student)
        self.assertEqual(DeletionRequest.objects.count(), 1)
        self.assertEqual(Notification.objects.filter(user=self.admin).count(), 1)
        self.client.post(reverse("privacy:cancel_request"))
        self.assertEqual(DeletionRequest.objects.get().status, "cancelled")
        self.act("delete")
        self.assertTrue(User.objects.filter(pk=self.student.pk).exists())

    @override_settings(EMAIL_READY=True)
    def test_delete_removes_records_and_files(self):
        course = Course.objects.create(title="K", slug="k", description="d", teacher=self.teacher)
        mine, shared = (default_storage.save(f"submissions/{n}.zip", ContentFile(b"x")) for n in ("a", "b"))
        task, friend = mk_assignment(course, kind="final"), mk_user("dost")
        for student, name in ((self.student, mine), (self.student, shared), (friend, shared)):
            Submission.objects.create(assignment=task, student=student, zip_file=name)
        form = FormDefinition.objects.create(title="F", slug="f", purpose="custom")
        FormSubmission.objects.create(form=form, user=self.student, data={"Telefon": "1"})
        self.ask(self.student)
        self.act("delete")
        self.assertFalse(User.objects.filter(pk=self.student.pk).exists())
        self.assertFalse(FormSubmission.objects.exists())
        self.assertEqual((default_storage.exists(mine), default_storage.exists(shared)), (False, True))
        row = DeletionRequest.objects.get()
        self.assertEqual((row.user, row.reason, row.status, row.handled_by), (None, "", "done", self.admin))
        self.assertEqual(mail.outbox[-1].to, ["talaba@t.uz"])
        self.assertContains(self.client.get(reverse("privacy:requests")), "Öçirilgan hisob")

    def test_reject_needs_a_reason(self):
        self.ask(self.student)
        self.act("reject")
        self.assertEqual(DeletionRequest.objects.get().status, "pending")
        self.act("reject", answer="Sertifikat kerak bo'ladi")
        self.assertEqual(DeletionRequest.objects.get().status, "rejected")
        self.login(self.student)
        self.assertContains(self.client.get(self.url), "Sertifikat kerak")
        self.assertContains(self.client.get(self.url), 'name="password"')

    def test_teacher_courses_stay(self):
        course = Course.objects.create(title="K", slug="k", description="d", teacher=self.teacher)
        self.ask(self.teacher)
        self.login(self.admin)
        self.assertContains(self.client.get(reverse("privacy:requests")), "öqituvçisiz")
        self.act("delete")
        course.refresh_from_db()
        self.assertIsNone(course.teacher)

    def test_access(self):
        self.login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertContains(self.client.get(reverse("accounts:admin_panel")), "Boşqaruv")
        self.ask(self.student)
        row = DeletionRequest.objects.get()
        for name, args in (("requests", []), ("policy_edit", []), ("request_action", [row.pk, "delete"])):
            self.assertEqual(self.client.post(reverse(f"privacy:{name}", args=args)).status_code, 403, name)
