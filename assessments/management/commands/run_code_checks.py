"""Kod topshiriqlarini tekshiruvchi doimiy jarayon: python manage.py run_code_checks

Serverda deploy/ditalim-kod.service orqali ishlaydi. Himoya to'liq ishlamasa boshlanmaydi.
"""
import logging
import os
import signal
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from assessments import autocheck, sandbox, trials
from assessments.models import CodeRunner

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Talabalar kodini ajratilgan muhitda tekshiradi"

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="Faqat himoyani sinab, natijani aytadi")
        parser.add_argument("--once", action="store_true", help="Navbat bo'shaguncha ishlab, to'xtaydi")

    def handle(self, *args, check, once, **options):
        try:
            sandbox.self_check([settings.BASE_DIR, settings.BASE_DIR / ".env", settings.MEDIA_ROOT])
            sandbox.memory_guard()
        except sandbox.SandboxError as e:
            raise CommandError(f"Tekshiruvchi boshlanmadi. {e}") from None
        languages = sandbox.available_languages()
        self.stdout.write(f"Himoya ishlayapti. Tillar: {', '.join(languages)}")
        if check:
            return
        self.running = True
        signal.signal(signal.SIGTERM, self.stop)
        os.umask(0o077)

        def beat():
            CodeRunner.objects.update_or_create(pk=1, defaults={"seen_at": timezone.now(), "languages": languages})

        while self.running:
            close_old_connections()
            beat()
            worked = False
            for queue in (trials, autocheck):       # navbatma-navbat: sinovlar baholashni, baholash sinovlarni to'xtatib qo'ymaydi
                job = queue.claim()
                if job is None:
                    continue
                worked = True
                try:
                    queue.process(job, beat)
                except Exception:                   # bitta ish butun navbatni to'xtatmasin; ish qayta urinishdan keyin o'qituvchiga qoladi
                    log.exception("Kod tekshiruvi: %s %s", type(job).__name__, job.pk)
                    queue.give_up(job)
            if not worked:
                if once:
                    return
                time.sleep(1)

    def stop(self, *args):
        self.running = False
