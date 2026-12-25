import re

from django.core import mail
from django.urls import reverse

from .helpers import PW, BaseTest, mk_user

NEW = "Yangi-parol-2027"


class PasswordTests(BaseTest):
    def setUp(self):
        self.user = mk_user("parolchi")

    def request_link(self, email="parolchi@t.uz"):
        resp = self.client.post(reverse("accounts:password_reset"), {"email": email})
        self.assertRedirects(resp, reverse("accounts:password_reset_done"))
        return re.search(r"https?://[^/]+(/\S+)", mail.outbox[-1].body).group(1) if mail.outbox else None

    def test_reset_flow_and_link_is_single_use(self):
        link = self.request_link()
        form_url = self.client.get(link).url
        resp = self.client.post(form_url, {"new_password1": NEW, "new_password2": NEW}, follow=True)
        self.assertContains(resp, "Parol yangilandi")
        self.assertTrue(self.client.login(username="parolchi", password=NEW))
        self.client.logout()
        self.assertContains(self.client.get(link, follow=True), "Havola yaroqsiz")

    def test_unknown_or_blocked_email_gets_no_mail_but_same_page(self):
        self.assertIsNone(self.request_link("yoq@t.uz"))
        self.user.is_active = False
        self.user.save()
        self.assertIsNone(self.request_link())

    def test_login_page_links_to_reset(self):
        self.assertContains(self.client.get(reverse("accounts:login")), reverse("accounts:password_reset"))

    def test_change_password_requires_old_one_and_keeps_session(self):
        url = reverse("accounts:password_change")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.login(self.user)
        self.client.post(url, {"old_password": "xato", "new_password1": NEW, "new_password2": NEW})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PW))
        resp = self.client.post(url, {"old_password": PW, "new_password1": NEW, "new_password2": NEW}, follow=True)
        self.assertContains(resp, "Parol almashtirildi")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW))
