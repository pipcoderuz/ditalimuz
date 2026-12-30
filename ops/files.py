"""Himoyalangan fayllar: talaba ishlari, dars fayllari va videolari, chat fayllari.

Ular MEDIA_ROOT da emas, alohida PRIVATE_MEDIA_ROOT papkasida turadi (nginx /media/ orqali bera olmaydi) va faqat
shu yerdagi `serve` orqali, ruxsati bor odamga beriladi. Shablonlarda avvalgidek `f.file.url` yoziladi.
Muharrir rasmlari, avatar, kurs muqovasi va sayt dizayni /media/ da ochiq qoladi.
"""
import asyncio
import logging
import os
import re
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, SuspiciousFileOperation
from django.core.files.storage import FileSystemStorage, default_storage
from django.db.models import Q
from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils._os import safe_join
from django.utils.http import content_disposition_header

log = logging.getLogger(__name__)

PRIVATE = ("submissions/", "topics/", "topic_videos/", "chat/", "javoblar/")
CHUNK = 256 * 1024
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg", ".mov": "video/quicktime"}


def is_private(name):
    return str(name).replace("\\", "/").startswith(PRIVATE)


def private_root():
    """Odatda media/ yonidagi private_media/."""
    if settings.PRIVATE_MEDIA_ROOT:
        return Path(settings.PRIVATE_MEDIA_ROOT)
    media = Path(settings.MEDIA_ROOT)
    return media.with_name(f"private_{media.name}")


def private_ready():
    """Himoyalangan papkaga yozib bo'ladimi (bo'lmasa, yaratib ko'riladi)."""
    root = private_root()
    try:
        root.mkdir(mode=0o750, exist_ok=True)
    except OSError:
        return False
    return os.access(root, os.W_OK | os.X_OK)


class MediaStorage(FileSystemStorage):
    def path(self, name):
        if not is_private(name):
            return super().path(name)
        private, public = safe_join(private_root(), name), super().path(name)
        if os.path.exists(private):
            return private
        if os.path.exists(public):                 # hali ko'chirilmagan eski fayl (move_private_files)
            return public
        if private_ready():
            return private
        log.error("Himoyalangan papkaga yozib bo'lmayapti: %s. Fayllar vaqtincha ochiq media/ papkasiga tushyapti.", private_root())
        return public

    def _save(self, name, content):
        if is_private(name) and private_ready():
            return FileSystemStorage(location=private_root())._save(name, content)
        return super()._save(name, content)

    def url(self, name):
        if name and is_private(name):
            return reverse("ops:file", args=[str(name).replace("\\", "/")])
        return super().url(name)


# ------------------------------------------------------------------ Ruxsat
def can_open_topic(user, topic):
    """Mavzu fayli va videosi mavzu sahifasi ochiladigan odamga beriladi. user — mehmon (AnonymousUser) ham bo'lishi mumkin."""
    from courses.access import CourseState, trial_open

    if trial_open(topic):                          # sinov darsi: mehmonga ham
        return True
    if not user.is_authenticated:
        return False
    course = topic.module.course
    if not course.can_view(user):
        return False
    return bool(CourseState(user, course).topic_access(topic))


def _find(user, name):
    """(ruxsat bormi, ko'rsatiladigan nom, tur) yoki yo'naltiriladigan manzil. Yozuvi yo'q fayl hech kimga berilmaydi."""
    from assessments.models import AnswerFile, Submission
    from community.models import ChatAttachment
    from courses.access import can_grade
    from courses.models import Topic, TopicFile

    if name.startswith(("chat/", "javoblar/")):              # o'z tekshiruvi bor sahifalari orqali beriladi
        row = (ChatAttachment if name.startswith("chat/") else AnswerFile).objects.filter(file=name).first()
        if row is None:
            raise Http404
        return row.get_absolute_url()
    if name.startswith("submissions/"):
        work = Submission.objects.filter(zip_file=name).select_related("assignment__course", "student").first()
        if work is None:
            raise Http404
        allowed = user.is_authenticated and (work.student_id == user.pk or can_grade(user, work.assignment.course, work.student))
        return allowed, name.rsplit("/", 1)[-1], ""
    # Kursdan nusxa olinganda bir fayl bir nechta mavzuda bo'ladi: bittasi ochiq bo'lsa yetadi
    if name.startswith("topics/"):
        rows = [(f.topic, f.name) for f in TopicFile.objects.filter(file=name).select_related("topic__module__course__teacher")]
        kind = ""
    else:
        rows = [(t, "") for t in Topic.objects.filter(Q(video_file=name) | Q(video_file_ru=name)).select_related("module__course__teacher")]
        kind = VIDEO_TYPES.get(Path(name).suffix.lower(), "")
    if not rows:
        raise Http404
    title = next((title for topic, title in rows if can_open_topic(user, topic)), None)
    return title is not None, title or name.rsplit("/", 1)[-1], kind


def serve(request, name):
    if not is_private(name):
        raise Http404
    found = _find(request.user, name)
    if isinstance(found, str):
        return redirect(found)
    allowed, filename, kind = found
    if not allowed:
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        raise PermissionDenied
    return file_response(request, name, filename, kind)


# ------------------------------------------------------------------ Faylni uzatish
def _span(header, size):
    """Range sarlavhasi: (boshi, oxiri), None — butun fayl, False — so'ralgan joy faylda yo'q."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not match or match.groups() == ("", ""):
        return None
    first, last = match.groups()
    if not first:                                  # oxirgi N bayt
        return (max(0, size - int(last)), size - 1) if int(last) and size else False
    start, end = int(first), min(int(last), size - 1) if last else size - 1
    if last and int(last) < start:
        return None
    return (start, end) if start < size else False


def _chunks(stream, left):
    with stream:
        while left > 0 and (data := stream.read(min(CHUNK, left))):
            left -= len(data)
            yield data


async def _achunks(stream, left):
    try:
        while left > 0 and (data := await asyncio.to_thread(stream.read, min(CHUNK, left))):
            left -= len(data)
            yield data
    finally:
        stream.close()


def file_response(request, name, filename, kind=""):
    """kind berilsa (video, rasm) sahifada ochiladi, aks holda faqat yuklab olinadi: yuborilgan HTML sayt nomidan ishlamasin.

    Video oldinga surilishi uchun Range qo'llanadi. PRIVATE_MEDIA_ACCEL berilsa, faylning o'zini nginx uzatadi."""
    content_type = kind or "application/octet-stream"
    try:
        path = default_storage.path(name)
        size = os.path.getsize(path)
        accel = settings.PRIVATE_MEDIA_ACCEL
        if accel and Path(path).is_relative_to(private_root()):
            response = HttpResponse(content_type=content_type)
            response["X-Accel-Redirect"] = accel.rstrip("/") + "/" + quote(Path(path).relative_to(private_root()).as_posix())
        else:
            span = _span(request.headers.get("Range", ""), size)
            if span is False:
                return HttpResponse(status=416, headers={"Content-Range": f"bytes */{size}"})
            start, end = span or (0, size - 1)
            stream = open(path, "rb")
            stream.seek(start)
            body = _achunks if hasattr(request, "scope") else _chunks          # ASGI'da butun fayl xotiraga yig'ilib qolmasin
            response = StreamingHttpResponse(body(stream, end - start + 1), status=206 if span else 200, content_type=content_type)
            response._resource_closers.append(stream.close)
            response["Content-Length"] = end - start + 1
            response["Accept-Ranges"] = "bytes"
            if span:
                response["Content-Range"] = f"bytes {start}-{end}/{size}"
    except (OSError, SuspiciousFileOperation) as exc:
        raise Http404 from exc
    response["Content-Disposition"] = content_disposition_header(not kind, filename)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=3600"
    return response


def attachment_response(request, attachment):
    """Chat va javob fayli (name, image_type bor model): rasm sahifada ko'rinadi, qolgani yuklab olinadi."""
    return file_response(request, attachment.file.name, attachment.name, attachment.image_type)


def exposed_files():
    """media/ da qolib ketgan, himoyalanishi kerak bo'lgan fayllar nomlari."""
    media = Path(settings.MEDIA_ROOT)
    for prefix in PRIVATE:
        for folder, _dirs, names in os.walk(media / prefix):
            for name in names:
                yield (Path(folder) / name).relative_to(media).as_posix()
