"""Telegram xizmati: python manage.py run_telegram. Serverda deploy/ditalim-telegram.service orqali doim ishlab turadi."""
import logging
import signal
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from telegram import api, schedule, service, worker

log = logging.getLogger(__name__)
SCHEDULE_EVERY = 300


class Command(BaseCommand):
    help = "Telegram xabarlarini, muddat eslatmalarini va haftalik xulosani yuboradi"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Bir marta aylanib, to'xtaydi")

    def handle(self, *args, once, **options):
        if not service.enabled():
            self.stdout.write("TELEGRAM_BOT_TOKEN berilmagan: Telegram xabarlari o'chiq.")
            return
        self.running = True
        signal.signal(signal.SIGTERM, self.stop)
        try:
            worker.connect()
        except api.TelegramError as e:
            worker.failed(e)
            raise CommandError(f"Bot ishga tushmadi. {e}") from None
        self.stdout.write("Telegram xizmati ishlayapti.")
        next_schedule = 0
        while self.running:
            close_old_connections()
            pause = 0
            try:
                worker.poll(0 if once else 3)
                pause = worker.deliver()
            except api.TelegramError as e:
                log.warning("Telegram: %s", e)
                worker.failed(e)
                pause = max(e.retry_after, 15)
            except Exception:
                log.exception("Telegram xizmati")
                pause = 15
            if time.monotonic() >= next_schedule or once:
                next_schedule = time.monotonic() + SCHEDULE_EVERY
                try:
                    schedule.run()
                    worker.clean_up()
                except Exception:                        # eslatmadagi xato xabarlarni to'xtatmasin
                    log.exception("Telegram: eslatma va xulosalar")
            if once:
                return
            self.wait(pause)

    def wait(self, seconds):
        until = time.monotonic() + seconds
        while self.running and time.monotonic() < until:
            time.sleep(min(1, max(until - time.monotonic(), 0)))

    def stop(self, *args):
        self.running = False
