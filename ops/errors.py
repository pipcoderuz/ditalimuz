"""Serverdagi xatolarni yig'ish: jurnalga tushgan har bir ERROR bazaga yoziladi, yangi xato haqida adminlarga bildirishnoma boradi.

Yozish alohida oqimda bajariladi: xato chiqqan so'rov kutib qolmaydi va uning bazadagi tranzaksiyasiga tegilmaydi.
Tashqi xizmatga hech narsa yuborilmaydi.
"""
import atexit
import hashlib
import logging
import queue
import re
import threading
import time
import traceback
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

KEEP_DAYS, KEEP_ROWS = 60, 300
SECRET_PAGES = {"password_reset_confirm", "email_confirm"}      # manzilida bir martalik kalit bor

_queue = queue.Queue(maxsize=200)
_lock = threading.Lock()
_worker = None


def _place(request):
    match = getattr(request, "resolver_match", None)
    path = f"/{match.route}" if match and match.url_name in SECRET_PAGES else request.path
    return f"{request.method} {path}"[:300]


def describe(record):
    """Jurnal yozuvidan saqlanadigan ma'lumot. Forma qiymatlari, cookie va parollar olinmaydi."""
    request = getattr(record, "request", None)
    exc = record.exc_info[1] if record.exc_info else None
    if exc is not None:
        frames = traceback.extract_tb(exc.__traceback__)
        project = [f for f in frames if str(settings.BASE_DIR) in f.filename and "site-packages" not in f.filename]
        spot = (project or frames or [None])[-1]
        where = f"{spot.filename}:{spot.name}" if spot else ""
        title, details = f"{type(exc).__name__}: {exc}", "".join(traceback.format_exception(exc))
        signature = f"{type(exc).__name__}|{where}"
    else:
        title, details = record.getMessage(), ""
        # request bilan kelgan matnda manzil bor: har sahifa alohida xato bo'lib ketmasin
        signature = record.name + "|" + re.sub(r"\d+", "#", str(record.msg))
    user = getattr(request, "user", None)
    return {
        "signature": hashlib.sha256(signature.encode()).hexdigest(), "title": title.replace("\x00", "")[:300],
        "details": details.replace("\x00", "")[-20000:], "place": _place(request) if hasattr(request, "path") else record.name[:300],
        "user_id": user.pk if user is not None and user.is_authenticated else None,
    }


def store(data):
    from django.db import transaction
    from django.db.models import F
    from django.urls import reverse

    from accounts.models import User
    from community.notify import notify_many
    from design.texts import lazy_text

    from .models import SiteError

    now = timezone.now()
    with transaction.atomic():
        row, created = SiteError.objects.get_or_create(signature=data["signature"], defaults={**data, "first_seen": now, "last_seen": now})
        fresh = created
        if not created:
            fresh = SiteError.objects.filter(pk=row.pk, is_open=False).update(is_open=True) == 1
            SiteError.objects.filter(pk=row.pk).update(**{k: v for k, v in data.items() if k != "signature"}, count=F("count") + 1, last_seen=now)
        if created:
            SiteError.objects.filter(last_seen__lt=now - timedelta(days=KEEP_DAYS)).delete()
            extra = SiteError.objects.order_by("-last_seen").values_list("pk", flat=True)[KEEP_ROWS:]
            SiteError.objects.filter(pk__in=list(extra)).delete()
    if fresh:
        notify_many(User.objects.filter(role=User.Role.ADMIN, is_active=True), lazy_text("notice.site_error", xato=row.title[:120]), reverse("ops:server") + "#xatolar")


def _work():
    from django.db import connection

    while True:
        data = _queue.get()
        try:
            store(data)
        except Exception:                    # baza ishlamayapti: xato baribir konsol jurnalida bor
            traceback.print_exc()
        finally:
            if _queue.empty():
                connection.close()
            _queue.task_done()


def flush(seconds=5):
    """Qisqa buyruq (backup, migrate) tugashidan oldin navbat yozib bo'linsin."""
    end = time.monotonic() + seconds
    while _queue.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.05)


class SiteErrorHandler(logging.Handler):
    def emit(self, record):
        global _worker
        if not settings.ERROR_REPORTS or threading.current_thread() is _worker:
            return
        try:
            _queue.put_nowait(describe(record))
            with _lock:
                if _worker is None or not _worker.is_alive():
                    _worker = threading.Thread(target=_work, name="site-errors", daemon=True)
                    _worker.start()
                    atexit.register(flush)
        except queue.Full:
            pass
        except Exception:
            self.handleError(record)


def not_probe(record):
    """Notanish domen bilan kelgan bot so'rovlari xato hisoblanmaydi."""
    return not record.name.startswith("django.security")
