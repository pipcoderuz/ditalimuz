"""Saytni zaxira nusxadagi holatga qaytaradi. Nusxadan keyin bazaga yozilgan hamma narsa yo'qoladi."""
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ops import backup


class Command(BaseCommand):
    help = __doc__
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("nusxa", nargs="?", help="Nusxa nomi (masalan 2026-12-29_030000) yoki «oxirgi». Berilmasa, ro'yxat chiqadi")
        parser.add_argument("--ha", action="store_true", help="Tasdiqlash so'ralmaydi")
        parser.add_argument("--faqat-baza", action="store_true", help="Fayllarga tegilmaydi")

    def handle(self, *args, nusxa, ha, **options):
        found = backup.all_backups()
        if not nusxa:
            self.stdout.write("\n".join(p.name for p in found) or f"{backup.folder()} da nusxa yo'q.")
            return
        chosen = found[0] if nusxa == "oxirgi" and found else next((p for p in found if p.name == nusxa), None)
        if chosen is None:
            raise CommandError(f"«{nusxa}» nusxasi {backup.folder()} da topilmadi.")
        if not ha:
            self.stdout.write(f"Baza {timezone.localtime(backup.taken_at(chosen)):%d.%m.%Y %H:%M} dagi holatga qaytadi. Undan keyingi yozuvlar yo'qoladi. Avval saytni to'xtating.")
            if input("Davom etish uchun «ha» deb yozing: ").strip().lower() != "ha":
                raise CommandError("Bekor qilindi.")
        try:
            returned = backup.restore(chosen, files=not options["faqat_baza"])
        except backup.BackupError as exc:
            raise CommandError(f"Tiklab bo'lmadi, baza o'zgarmadi. {exc}") from None
        self.stdout.write(f"{chosen.name} tiklandi. Qaytarilgan fayllar: {returned}.")
