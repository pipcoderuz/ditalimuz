"""Himoyalangan fayllar, kirish himoyasi va emailni tasdiqlash (ops)."""
import re
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import AnonymousUser
from django.core import mail
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from assessments.models import AnswerFile, Submission
from courses.models import Topic, TopicFile
from design.alphabet import to_new
from ops import emails, files, guard
from ops.models import ConfirmedEmail, LoginGuard

from .helpers import PW, BaseTest, enroll, full_course, mk_user


class TempMedia(BaseTest):
    def setUp(self):
        super().setUp()
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        (self.base / "media").mkdir()
        change = override_settings(MEDIA_ROOT=str(self.base / "media"))
        change.enable()
        self.addCleanup(change.disable)


class PrivateFileTests(TempMedia):
    def setUp(self):
        super().setUp()
        self.teacher, self.other_teacher = mk_user("t1", "teacher"), mk_user("t2", "teacher")
        self.student, self.mate, self.stranger = mk_user("s1"), mk_user("s2"), mk_user("s3")
        data = full_course(self.teacher)
        self.course = data.course
        self.assignment = self.course.assignments.first()
        self.topic = Topic.objects.filter(module__course=self.course).order_by("module__order", "order").first()
        self.course.quizzes.filter(kind="pretest").delete()                 # kirish testi darslarni yopib turmasin
        enroll(self.course, self.student)
        enroll(self.course, self.mate)
        self.work = Submission(assignment=self.assignment, student=self.student)
        self.work.zip_file.save("loyiha.zip", ContentFile(b"PK-ish"), save=False)
        self.work.save()

    def codes(self, url):
        out = {}
        for user in (self.student, self.teacher, self.mate, self.stranger, self.other_teacher):
            self.client.force_login(user)
            out[user.username] = self.client.get(url).status_code
        self.client.logout()
        out["guest"] = self.client.get(url).status_code
        return out

    def test_submission_only_for_owner_and_teacher(self):
        url = self.work.zip_file.url
        self.assertTrue(url.startswith("/fayl/submissions/"))
        self.assertEqual(self.codes(url), {"s1": 200, "t1": 200, "s2": 403, "s3": 403, "t2": 403, "guest": 302})
        self.assertFalse((self.base / "media" / "submissions").exists())                       # nginx /media/ dan bera olmaydi
        self.login(self.student)
        response = self.client.get(url)
        self.assertEqual((response.getvalue(), response["Content-Type"]), (b"PK-ish", "application/octet-stream"))
        self.assertIn("attachment", response["Content-Disposition"])

    def test_topic_file_and_video_follow_the_lesson(self):
        f = TopicFile.objects.create(topic=self.topic, file=ContentFile(b"<script>1</script>", name="dars.html"))
        self.topic.video_file.save("v.mp4", ContentFile(b"0123456789"))
        for url in (f.file.url, self.topic.video_file.url):
            self.assertEqual(self.codes(url), {"s1": 200, "t1": 200, "s2": 200, "s3": 403, "t2": 200, "guest": 302})
        self.login(self.student)
        response = self.client.get(f.file.url)
        self.assertEqual(response["Content-Type"], "application/octet-stream")                  # HTML sahifa bo'lib ochilmaydi
        self.assertIn('filename="dars.html"', response["Content-Disposition"])
        self.assertContains(self.client.get(self.topic.get_absolute_url()), self.topic.video_file.url)
        self.course.is_published = False
        self.course.save()
        self.assertEqual(self.codes(f.file.url), {"s1": 403, "t1": 200, "s2": 403, "s3": 403, "t2": 403, "guest": 302})

    def test_video_seeking(self):
        self.topic.video_file.save("v.mp4", ContentFile(b"0123456789"))
        self.login(self.student)
        for header, code, body, span in (("bytes=2-4", 206, b"234", "bytes 2-4/10"), ("bytes=7-", 206, b"789", "bytes 7-9/10"), ("bytes=-3", 206, b"789", "bytes 7-9/10"),
                                         ("bytes=0-99", 206, b"0123456789", "bytes 0-9/10"), ("bytes=5-2", 200, b"0123456789", None), ("xato", 200, b"0123456789", None)):
            response = self.client.get(self.topic.video_file.url, headers={"Range": header})
            self.assertEqual((response.status_code, response.getvalue(), response.get("Content-Range")), (code, body, span), header)
            self.assertEqual(response["Content-Length"], str(len(body)))
        self.assertEqual(self.client.get(self.topic.video_file.url, headers={"Range": "bytes=10-"}).status_code, 416)

    def test_answer_and_chat_files_go_through_their_own_check(self):
        f = AnswerFile.objects.create(submission=self.work, file=ContentFile(b"x", name="a.py"), name="a.py")
        self.assertTrue(f.file.name.startswith("javoblar/"))
        self.login(self.student)
        self.assertRedirects(self.client.get(f.file.url), f.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(self.client.get(f.get_absolute_url()).getvalue(), b"x")
        self.login(self.mate)
        self.assertEqual(self.client.get(f.file.url, follow=True).status_code, 403)

    def test_unknown_and_foreign_paths(self):
        self.login(mk_user("boss", "admin"))
        default_storage.save("submissions/yozuvsiz.zip", ContentFile(b"x"))
        for name in ("submissions/yozuvsiz.zip", "submissions/../../.env", "topics/yoq.pdf", "avatars/a.png", "submissions/"):
            self.assertEqual(self.client.get("/fayl/" + name).status_code, 404, name)

    def test_public_files_stay_public(self):
        name = default_storage.save("uploads/rich/a.png", ContentFile(b"x"))
        self.assertEqual(default_storage.url(name), "/media/uploads/rich/a.png")
        self.assertTrue((self.base / "media" / name).exists())
        self.assertFalse(files.can_open_topic(AnonymousUser(), self.topic))

    def test_old_files_work_before_and_after_moving(self):
        old = self.base / "media" / "submissions" / "2026" / "01" / "eski.zip"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"eski")
        Submission.objects.filter(pk=self.work.pk).update(zip_file="submissions/2026/01/eski.zip")
        self.login(self.student)
        url = "/fayl/submissions/2026/01/eski.zip"
        self.assertEqual(self.client.get(url).getvalue(), b"eski")
        self.assertEqual(list(files.exposed_files()), ["submissions/2026/01/eski.zip"])
        call_command("move_private_files", verbosity=0, stdout=mock.Mock())
        call_command("move_private_files", verbosity=0, stdout=mock.Mock())
        self.assertFalse(old.exists())
        self.assertEqual(list(files.exposed_files()), [])
        self.assertEqual(self.client.get(url).getvalue(), b"eski")

    @override_settings(PRIVATE_MEDIA_ACCEL="/himoyalangan/")
    def test_nginx_sends_the_file(self):
        self.login(self.student)
        response = self.client.get(self.work.zip_file.url)
        self.assertEqual((response["X-Accel-Redirect"], response.content), ("/himoyalangan/" + self.work.zip_file.name, b""))

    def test_upload_survives_missing_private_folder(self):
        with mock.patch("ops.files.private_ready", return_value=False), self.assertLogs("ops.files", "ERROR"):
            name = default_storage.save("topics/a.pdf", ContentFile(b"x"))
        self.assertTrue((self.base / "media" / name).exists())
        self.assertTrue(default_storage.url(name).startswith("/fayl/"))


class ClientIpTests(SimpleTestCase):
    def ip(self, remote, **headers):
        return guard.client_ip(RequestFactory().get("/", REMOTE_ADDR=remote, **headers))

    def test_only_own_nginx_is_trusted(self):
        self.assertEqual(self.ip("9.9.9.9", HTTP_X_FORWARDED_FOR="1.1.1.1"), "9.9.9.9")
        self.assertEqual(self.ip("127.0.0.1", HTTP_X_FORWARDED_FOR="1.1.1.1, 8.8.8.8"), "8.8.8.8")            # birinchisini tashrifchi o'zi yozgan
        self.assertEqual(self.ip("127.0.0.1", HTTP_X_REAL_IP="8.8.8.8"), "8.8.8.8")
        self.assertEqual(self.ip("127.0.0.1"), "")

    def test_cloudflare(self):
        self.assertEqual(self.ip("127.0.0.1", HTTP_X_FORWARDED_FOR="5.5.5.5, 172.68.1.1", HTTP_CF_CONNECTING_IP="5.5.5.5"), "5.5.5.5")
        self.assertEqual(self.ip("127.0.0.1", HTTP_X_FORWARDED_FOR="8.8.8.8", HTTP_CF_CONNECTING_IP="5.5.5.5"), "8.8.8.8")


class LoginGuardTests(BaseTest):
    def setUp(self):
        self.user = mk_user("ali")

    def try_login(self, username="ali", password="xato", ip="8.8.8.8"):
        return self.client.post(reverse("accounts:login"), {"username": username, "password": password}, headers={"X-Forwarded-For": ip})

    def later(self, **delta):
        for row in LoginGuard.objects.all():
            row.last_failure -= timedelta(**delta)
            row.blocked_until = row.blocked_until and row.blocked_until - timedelta(**delta)
            row.save()

    def test_wait_after_five_mistakes(self):
        for _ in range(4):
            self.assertNotContains(self.try_login(), to_new("daqiqadan keyin"))
        self.assertContains(self.try_login(), "1 daqiqadan keyin")
        self.assertContains(self.try_login(password=PW), "1 daqiqadan keyin")                  # to'g'ri parol ham kutadi
        self.later(minutes=2)
        self.assertContains(self.try_login(), "5 daqiqadan keyin")                             # kutgandan keyingi xato uzoqroq
        self.assertEqual(LoginGuard.objects.order_by("-failures").first().failures, 6)         # kutish paytidagi urinish sanalmaydi
        self.later(minutes=6)
        self.assertRedirects(self.try_login(password=PW), "/")
        self.client.logout()
        self.assertNotContains(self.try_login(), "daqiqadan keyin")                            # muvaffaqiyatli kirish hisobni tozalaydi

    def test_attacker_cannot_lock_the_owner_out(self):
        for _ in range(7):
            self.try_login(ip="6.6.6.6")
        self.assertRedirects(self.try_login(password=PW, ip="8.8.8.8"), "/")

    def test_many_logins_from_one_address(self):
        with mock.patch.object(guard, "IP_TRIES", 6):
            for n in range(6):
                self.try_login(username=f"u{n}")
            self.assertContains(self.try_login(password=PW), "15 daqiqadan keyin")
            self.assertRedirects(self.try_login(password=PW, ip="7.7.7.7"), "/")

    def test_unknown_address_never_blocks_everyone(self):
        with mock.patch.object(guard, "IP_TRIES", 3):
            for n in range(5):
                self.client.post(reverse("accounts:login"), {"username": f"u{n}", "password": "xato"})
            self.assertRedirects(self.client.post(reverse("accounts:login"), {"username": "ali", "password": PW}), "/")

    def test_admin_login_uses_the_same_page(self):
        self.assertRedirects(self.client.get("/admin/", follow=True), "/accounts/login/?next=/admin/")

    def test_existing_users_still_log_in(self):
        """Emaili yo'q, takrorlangan yoki tasdiqlanmagan hisoblar avvalgidek kiradi, pochta sozlangan bo'lsa ham."""
        User.objects.filter(pk=self.user.pk).update(email="")
        mk_user("vali")
        User.objects.filter(pk=mk_user("gani").pk).update(email="vali@t.uz")
        for ready in (False, True):
            for name in ("ali", "vali", "gani"):
                with self.subTest(name, ready=ready), override_settings(EMAIL_READY=ready):
                    self.assertRedirects(self.try_login(name, PW), "/")
                    self.client.logout()


class EmailTests(BaseTest):
    def data(self, **kw):
        return {"role": "student", "username": "yangi", "first_name": "A", "last_name": "B", "email": "yangi@t.uz", "password1": PW, "password2": PW, **kw}

    def link(self):
        return re.search(r"http://testserver(\S+)", mail.outbox[-1].body)[1]

    @override_settings(EMAIL_READY=True)
    def test_register_and_confirm(self):
        self.assertRedirects(self.client.post(reverse("accounts:register"), self.data()), "/")
        user = User.objects.get(username="yangi")
        self.assertEqual(mail.outbox[0].to, ["yangi@t.uz"])
        self.assertContains(self.client.get("/"), "hali tasdiqlanmagan")
        self.client.get(self.link())
        self.assertTrue(emails.is_confirmed(user))
        self.assertNotContains(self.client.get("/"), "hali tasdiqlanmagan")

    def test_no_mail_settings_no_mail_no_note(self):
        self.assertRedirects(self.client.post(reverse("accounts:register"), self.data()), "/")
        self.assertEqual(mail.outbox, [])
        self.assertNotContains(self.client.get("/"), "hali tasdiqlanmagan")
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("accounts:password_reset")), 'name="email"')

    @override_settings(EMAIL_READY=True)
    def test_broken_mail_server_does_not_stop_registration(self):
        with mock.patch("ops.emails.send_mail", side_effect=OSError), self.assertLogs("ops.emails", "ERROR"):
            self.assertRedirects(self.client.post(reverse("accounts:register"), self.data()), "/")

    def test_duplicate_email_is_refused_only_when_new(self):
        owner = mk_user("vali")
        self.assertContains(self.client.post(reverse("accounts:register"), self.data(email="VALI@t.uz")), to_new("Bu email bilan hisob ochilgan"))
        twin = mk_user("gani")
        User.objects.filter(pk=twin.pk).update(email=owner.email)
        self.client.force_login(User.objects.get(pk=twin.pk))
        same = {"first_name": "Gani", "last_name": "T", "email": owner.email}
        self.assertRedirects(self.client.post(reverse("accounts:profile"), same), reverse("accounts:profile"))        # avvaldan takrorlangan: saqlanaveradi
        self.client.post(reverse("accounts:profile"), {**same, "email": "gani2@t.uz"})
        self.assertContains(self.client.post(reverse("accounts:profile"), same), to_new("Bu email bilan hisob ochilgan"))

    @override_settings(EMAIL_READY=True)
    def test_changed_email_is_confirmed_again_and_old_link_dies(self):
        user = mk_user("ali")
        emails.confirm(user)
        self.login(user)
        for address in ("a1@t.uz", "a2@t.uz"):
            self.client.post(reverse("accounts:profile"), {"first_name": "Ali", "last_name": "T", "email": address})
        first, second = (re.search(r"http://testserver(\S+)", m.body)[1] for m in mail.outbox)
        user.refresh_from_db()
        self.client.get(first)
        self.assertFalse(emails.is_confirmed(user))
        self.client.get(second)
        self.assertTrue(emails.is_confirmed(user))
        ConfirmedEmail.objects.all().delete()
        with mock.patch("django.core.signing.time.time", return_value=(timezone.now() + timedelta(days=4)).timestamp()):
            self.client.get(second)
        self.assertFalse(emails.is_confirmed(user))

    @override_settings(EMAIL_READY=True)
    def test_resend_is_limited(self):
        self.login(mk_user("ali"))
        for _ in range(8):
            self.client.post(reverse("ops:email_resend"))
        self.assertEqual(len(mail.outbox), 5)

    @override_settings(EMAIL_READY=True)
    def test_password_reset_confirms_email_and_is_limited(self):
        user = mk_user("ali")
        for _ in range(8):
            self.client.post(reverse("accounts:password_reset"), {"email": user.email})
        self.assertEqual(len(mail.outbox), 5)
        page = self.client.get(self.link(), follow=True)
        self.client.post(page.redirect_chain[-1][0], {"new_password1": "Yangi-Parol-77", "new_password2": "Yangi-Parol-77"})
        self.assertTrue(emails.is_confirmed(User.objects.get(pk=user.pk)))
