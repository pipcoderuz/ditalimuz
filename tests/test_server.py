"""Zaxira nusxa, tiklash, xatolar jurnali va «Server holati» sahifasi (ops)."""
import logging
import os
import shutil
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest import mock, skipUnless

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase, override_settings
from django.urls import resolve, reverse
from django.utils import timezone

from accounts.models import User
from community.models import Notification
from ops import backup, errors
from ops.models import BackupRun, SiteError

from .helpers import BaseTest, mk_user


class BackupTests(TransactionTestCase):
    """Haqiqiy nusxa olib, bazani buzib, qaytaradi (PostgreSQL'da pg_dump bilan)."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.media, self.private = self.base / "media", self.base / "private_media"
        for path in (self.media / "avatars", self.private / "submissions"):
            path.mkdir(parents=True)
        (self.media / "avatars" / "a.png").write_bytes(b"rasm")
        (self.private / "submissions" / "ish.zip").write_bytes(b"ish")
        change = override_settings(MEDIA_ROOT=str(self.media), BACKUP_DIR=str(self.base / "zaxira"))
        change.enable()
        self.addCleanup(change.disable)

    def take(self, day=0, **kw):
        """day — necha kun oldingi nusxa bo'lib ko'rinsin."""
        path, size = backup.create(**kw)
        name = f"{timezone.localtime() - timedelta(days=day):%Y-%m-%d_%H%M%S}"
        return path.rename(path.with_name(name)) if day else path, size

    @skipUnless(connection.vendor == "postgresql", "faqat PostgreSQL: sqlite testda xotirada turadi")
    def test_backup_and_restore(self):
        mk_user("ali")
        out = StringIO()
        call_command("backup", stdout=out)
        self.assertIn("Zaxira nusxa tayyor", out.getvalue())
        self.assertTrue(BackupRun.objects.get().ok)
        path = backup.all_backups()[0]
        self.assertEqual(oct(path.parent.stat().st_mode & 0o777), "0o700")
        User.objects.all().delete()
        mk_user("begona")
        with connection.cursor() as cursor:                          # nusxadan keyin paydo bo'lgan jadval ham ketadi
            cursor.execute("CREATE TABLE yangi_jadval (id int)")
        (self.private / "submissions" / "ish.zip").unlink()
        (self.media / "avatars" / "yangi.png").write_bytes(b"y")
        call_command("restore_backup", "oxirgi", "--ha", stdout=out)
        self.assertEqual(list(User.objects.values_list("username", flat=True)), ["ali"])
        self.assertNotIn("yangi_jadval", connection.introspection.table_names())
        self.assertEqual((self.private / "submissions" / "ish.zip").read_bytes(), b"ish")
        self.assertTrue((self.media / "avatars" / "yangi.png").exists())
        mk_user("vali")                                              # id hisoblagichlari ham joyida

    @skipUnless(connection.vendor == "postgresql", "faqat PostgreSQL")
    def test_broken_dump_changes_nothing(self):
        mk_user("ali")
        path, _ = self.take()
        (path / "baza.dump").write_bytes((path / "baza.dump").read_bytes()[:3000])
        with self.assertRaises(CommandError):
            call_command("restore_backup", path.name, "--ha")
        self.assertTrue(User.objects.filter(username="ali").exists())

    def test_unchanged_files_share_space(self):
        first, _ = self.take(day=1)
        (self.media / "avatars" / "b.png").write_bytes(b"b")
        second, _ = self.take()
        one, two = (p / "media" / "avatars" / "a.png" for p in (first, second))
        self.assertEqual(one.stat().st_ino, two.stat().st_ino)
        self.assertFalse((first / "media" / "avatars" / "b.png").exists())
        self.assertEqual((second / "media" / "avatars" / "b.png").read_bytes(), b"b")
        shutil.rmtree(first)
        self.assertEqual(two.read_bytes(), b"rasm")

    def test_failure_is_reported(self):
        mk_user("boss", "admin")
        with mock.patch("ops.backup._dump_database", side_effect=backup.BackupError("pg_dump: ulanmadi")), self.assertRaises(CommandError):
            call_command("backup")
        self.assertEqual(BackupRun.objects.get().error, "pg_dump: ulanmadi")
        self.assertEqual(Notification.objects.get().url, reverse("ops:server"))
        self.assertEqual(backup.all_backups(), [])
        self.assertEqual(os.listdir(self.base / "zaxira"), [])       # chala nusxa qolmaydi

    def test_full_disk(self):
        with mock.patch("ops.backup.shutil.disk_usage", return_value=mock.Mock(free=1000)), self.assertRaisesMessage(backup.BackupError, "joy yetmaydi"):
            backup.create()


class KeepTests(SimpleTestCase):
    def test_week_of_days_and_month_of_weeks(self):
        with tempfile.TemporaryDirectory() as tmp:
            now, all_ = timezone.now(), []
            for day in range(60):
                path = Path(tmp, f"{timezone.localtime(now - timedelta(days=day, minutes=1)):%Y-%m-%d_%H%M%S}")
                (path / "media").mkdir(parents=True)
                all_.append(path)
            ages = sorted((now - backup.taken_at(p)).days for p in backup.keep(all_, now))
        self.assertEqual(ages[:7], list(range(7)))
        self.assertIn(len(ages), (11, 12))
        self.assertLessEqual(ages[-1], 35)

    def test_last_file_backup_survives_many_database_only_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp, "2026-01-01_030000"), Path(tmp, "2026-03-01_030000")
            (old / "media").mkdir(parents=True)
            new.mkdir()
            self.assertEqual(backup.keep([new, old], timezone.now()), {new, old})


class SiteErrorTests(BaseTest):
    def setUp(self):
        self.admin = mk_user("boss", "admin")

    def record(self, exc=None, request=None, msg="Xato"):
        try:
            raise exc
        except Exception:
            import sys
            info = sys.exc_info()
        record = logging.LogRecord("django.request", logging.ERROR, __file__, 1, msg, (), info)
        record.request = request
        return errors.describe(record)

    def test_same_error_is_one_row_and_one_notice(self):
        for n in range(3):
            errors.store(self.record(ValueError(f"x{n}")))
        row = SiteError.objects.get()
        self.assertEqual((row.count, row.title), (3, "ValueError: x2"))
        self.assertEqual(Notification.objects.filter(user=self.admin).count(), 1)
        self.login(self.admin)
        page = self.client.get(reverse("ops:server"))
        self.assertContains(page, "ValueError: x2")
        self.assertContains(page, "3 marta")
        self.client.post(reverse("ops:error_close", args=[row.pk]))
        self.assertNotContains(self.client.get(reverse("ops:server")), "ValueError")
        errors.store(self.record(ValueError("yana")))                 # yopilgan xato qaytsa, yana xabar
        self.assertEqual(Notification.objects.filter(user=self.admin).count(), 2)

    def test_reset_token_is_not_saved(self):
        request = RequestFactory().get("/accounts/parol/tiklash/MQ/maxfiy-kalit/?parol=1")
        request.resolver_match = resolve(request.path)
        self.assertNotIn("maxfiy", str(self.record(ValueError(), request)["place"]))

    def test_site_error_page_and_handler(self):
        self.client.raise_request_exception = False
        with mock.patch("accounts.views.render", side_effect=RuntimeError("portladi")), override_settings(ERROR_REPORTS=True), \
                mock.patch("ops.errors._queue.put_nowait") as put, mock.patch("ops.errors.threading.Thread"), mock.patch("ops.errors._worker", None):
            response = self.client.get("/")
        self.assertContains(response, "Administratorga xabar yuborildi", status_code=500)
        self.assertEqual(put.call_args[0][0]["title"], "RuntimeError: portladi")
        self.assertEqual(put.call_args[0][0]["place"], "GET /")

    def test_page_is_for_admins(self):
        for user, code in ((mk_user("s1"), 403), (mk_user("t1", "teacher"), 403), (self.admin, 200)):
            self.login(user)
            self.assertEqual(self.client.get(reverse("ops:server")).status_code, code)
