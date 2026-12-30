"""Hisobni o'chirish: bazadagi yozuvlar bilan birga diskdagi fayllar (avatar, yuborilgan ishlar, chat fayllari) ham o'chadi."""
import logging
from collections import defaultdict

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.mail import send_mail
from django.db import models, router, transaction
from django.db.models.deletion import Collector
from django.utils import timezone, translation

from design.language import user_language
from design.models import FormSubmission
from design.texts import get_text

from .models import DeletionRequest

log = logging.getLogger(__name__)


def _files(user):
    """{(model, maydon): fayl nomlari} — hisob bilan birga o'chadigan hamma yozuvlardagi fayllar."""
    collector = Collector(using=router.db_for_write(type(user), instance=user))
    collector.collect([user])
    found = defaultdict(set)
    rows = [(model, objects) for model, objects in collector.data.items()] + [(q.model, q) for q in collector.fast_deletes]
    for model, objects in rows:
        fields = [f.attname for f in model._meta.concrete_fields if isinstance(f, models.FileField)]
        for obj in objects if fields else ():
            for name in fields:
                if getattr(obj, name):
                    found[model, name].add(getattr(obj, name).name)
    return found


def _remove(found):
    for (model, field), names in found.items():
        for name in names - set(model._base_manager.filter(**{f"{field}__in": names}).values_list(field, flat=True)):      # boshqa yozuvda ham turgan fayl qoladi
            try:
                default_storage.delete(name)
            except OSError:
                log.exception("Hisob o'chirildi, lekin fayli qoldi: %s", name)


@transaction.atomic
def delete_account(user, by=None):
    """Administrator ochiq so'rovi bor yoki yo'q foydalanuvchini o'chiradi."""
    files = _files(user)
    DeletionRequest.objects.filter(user=user, status=DeletionRequest.Status.PENDING).update(
        status=DeletionRequest.Status.DONE, handled_at=timezone.now(), handled_by=by)
    DeletionRequest.objects.filter(user=user).update(reason="", answer="")
    user.delete()
    transaction.on_commit(lambda: _remove(files))


def fulfil(request_row, by):
    """O'zi so'ragan foydalanuvchi: ism va telefoni bo'lishi mumkin bo'lgan forma javoblari ham o'chadi, emailiga xabar ketadi."""
    user, email = request_row.user, request_row.user.email
    with translation.override(user_language(user)):
        subject, text = get_text("erase.mail_subject"), get_text("erase.mail_text")
    with transaction.atomic():
        FormSubmission.objects.filter(user=user).delete()
        delete_account(user, by)
    if settings.EMAIL_READY and email:
        try:
            send_mail(subject, text, None, [email])
        except Exception:
            log.exception("Hisob o'chirilgani haqidagi xat yuborilmadi")
