"""Baza va fayllardan zaxira nusxa oladi. Serverda har kuni ditalim-zaxira.timer ishga tushiradi."""
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from django.template.defaultfilters import filesizeformat
from django.urls import reverse
from django.utils import timezone

from ops import backup


class Command(BaseCommand):
    help = __doc__
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--faqat-baza", action="store_true", help="Fayllarsiz, faqat baza")

    def handle(self, *args, **options):
        started, size = timezone.now(), 0
        try:
            path, size = backup.create(files=not options["faqat_baza"])
            backup.prune()
            error = ""
        except backup.BackupError as exc:
            error = str(exc)
        except OSError as exc:
            error = f"Eski nusxalarni tozalab bo'lmadi: {exc}"
        if not options["faqat_baza"]:
            self._report(started, size, error)
        if error:
            raise CommandError(error)
        self.stdout.write(f"Zaxira nusxa tayyor: {path} (+{filesizeformat(size)})")

    def _report(self, started, size, error):
        from accounts.models import User
        from community.notify import notify_many
        from design.texts import lazy_text
        from ops.models import BackupRun

        try:
            BackupRun.objects.create(started_at=started, ok=not error, size=size, error=error)
            BackupRun.objects.filter(pk__in=list(BackupRun.objects.values_list("pk", flat=True)[60:])).delete()
            if error:
                notify_many(User.objects.filter(role=User.Role.ADMIN, is_active=True), lazy_text("notice.backup_failed"), reverse("ops:server"))
        except DatabaseError as exc:                  # birinchi yangilashda jadval hali yo'q: nusxaning o'zi muhimroq
            self.stderr.write(f"Natija saytga yozilmadi: {exc}")
