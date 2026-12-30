"""Talaba ishlari, dars va chat fayllarini ochiq media/ dan himoyalangan papkaga ko'chiradi. Qayta ishga tushirish xavfsiz."""
import os
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from ops.files import exposed_files, private_ready, private_root


class Command(BaseCommand):
    help = __doc__
    requires_system_checks = []

    def handle(self, *args, **options):
        media, root = Path(settings.MEDIA_ROOT), private_root()
        if not private_ready():
            raise CommandError(f"{root} papkasiga yozib bo'lmayapti. Uni sayt foydalanuvchisi nomiga yarating.")
        if os.geteuid() == 0 and media.exists():             # root ishga tushirsa ham, papkalar sayt foydalanuvchisiniki bo'lsin
            shutil.chown(root, media.stat().st_uid, media.stat().st_gid)
        moved, kept = 0, []
        for name in list(exposed_files()):
            source, target = media / name, root / name
            if target.exists():
                kept.append(name)
                continue
            self._folders(media, root, target.parent)
            shutil.move(source, target)                       # bitta diskda bo'lsa nomi almashadi, egasi va vaqti saqlanadi
            moved += 1
        self.stdout.write(f"{moved} ta fayl {root} papkasiga ko'chirildi.")
        if kept:
            raise CommandError(f"{len(kept)} ta fayl ko'chirilmadi, chunki {root} da shu nomli fayl bor. Birinchisi: {kept[0]}")

    @staticmethod
    def _folders(media, root, folder):
        for part in reversed([folder, *folder.parents]):
            if part.is_relative_to(root) and not part.exists():
                part.mkdir(mode=0o750)
                if os.geteuid() == 0:
                    like = media / part.relative_to(root)
                    shutil.chown(part, like.stat().st_uid, like.stat().st_gid)
