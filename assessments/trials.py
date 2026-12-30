"""«Sinab ko'rish»: talaba kodini topshirishdan oldin ochiq misollarda (CodeTest.is_open) ishga tushirib ko'radi.

Baho qo'yilmaydi, o'qituvchiga ko'rinmaydi, yopiq testlar ishlatilmaydi. Kod shu yerda emas, tekshiruvchi jarayonda (run_code_checks)
xuddi baholashdagi himoya bilan ishlaydi. Har topshiriqda talabaning faqat oxirgi sinovi saqlanadi, kod matni tekshirilgach o'chiriladi.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from accounts.models import User
from design.texts import get_text, tr

from . import answers, autocheck, codeutils
from .models import AnswerFile, CodeRun, CodeTrial

WAIT = timedelta(minutes=2)         # shundan ko'p kutgan sinov yo'qolgan hisoblanadi: tekshiruvchi to'xtab qolgan
Status = CodeRun.Status
PENDING = (Status.QUEUED, Status.RUNNING)


class Busy(Exception):
    """Talabaning avvalgi sinovi hali tugamagan."""


def examples(assignment):
    """Sinab ko'rish mumkin bo'lsa ochiq misollar, aks holda [] (tekshirish yoqilmagan, tekshiruvchi ishlamayapti, ochiq misol yo'q)."""
    check = autocheck.active_check(assignment)
    if check is None:
        return []
    found = list(check.tests.filter(is_open=True))
    return found if found and autocheck.runner_state(check.language) == "ok" else []


def sources(assignment, student, html="", files=(), remove=(), archive=None, strip_root=False):
    """Formadagi, hali yuborilmagan kod: matndagi kod bloklari, tanlangan fayllar va javobda oldindan turgan fayllar."""
    if archive is not None:                             # modul topshirig'i va yakuniy loyiha: ZIP yoki GitHub arxivi
        return codeutils.named_once(codeutils.read_sources(archive, strip_root=strip_root)), False
    items = codeutils.typed_sources(html)
    kept = answers.kept_files("assignment", answers.current("assignment", assignment, student), remove)
    for f in [*kept, *(AnswerFile(file=f, name=f.name, size=f.size) for f in files)]:
        items += codeutils.attachment_sources(f)
    return codeutils.named_once(items), True


def busy(student):
    return CodeTrial.objects.filter(student=student, status__in=PENDING, queued_at__gt=timezone.now() - WAIT).exists()


@transaction.atomic
def start(assignment, student, items, joined):
    """Navbatga qo'yadi. Ishga tushiriladigan fayl topilmasa — None."""
    User.objects.select_for_update().get(pk=student.pk)          # bir vaqtda ikki marta bosilganda ham bittasi navbatga tushadi
    if busy(student):
        raise Busy
    files, entry = autocheck.prepare_sources(autocheck.active_check(assignment).language, items, joined)
    if entry is None:
        return None
    clean = {path.replace("\x00", ""): text.replace("\x00", "") for path, text in files.items()}
    return CodeTrial.objects.update_or_create(assignment=assignment, student=student, defaults={
        "files": clean, "entry": entry, "status": Status.QUEUED, "queued_at": timezone.now(), "results": [], "build_error": "", "note": "",
    })[0]


# ------------------------------------------------------------------ Tekshiruvchi jarayon
def claim():
    fresh = CodeTrial.objects.filter(status=Status.QUEUED, queued_at__gt=timezone.now() - WAIT)
    for trial in fresh.order_by("queued_at", "id")[:5]:
        if CodeTrial.objects.filter(pk=trial.pk, status=Status.QUEUED, queued_at=trial.queued_at).update(status=Status.RUNNING):
            return trial
    return None


def process(trial, beat=lambda: None):
    check = autocheck.active_check(trial.assignment)
    tests = list(check.tests.filter(is_open=True)) if check else []
    if not tests:
        return finish(trial, Status.FAILED, note="off")
    _, results, build_error = autocheck.check_code(check, trial.files, trial.entry, beat, tests)
    return finish(trial, Status.DONE, results=results, build_error=build_error, note="build" if build_error else "")


def give_up(trial):
    return finish(trial, Status.FAILED, note="sandbox")


def finish(trial, status, **result):
    """Shu orada yangi sinov boshlangan bo'lsa, eskisining natijasi yozilmaydi."""
    return bool(CodeTrial.objects.filter(pk=trial.pk, status=Status.RUNNING, queued_at=trial.queued_at).update(status=status, files={}, **result))


# ------------------------------------------------------------------ Ko'rsatish
def context(trial):
    waiting = trial.status in PENDING
    lost = waiting and trial.queued_at < timezone.now() - WAIT
    rows = autocheck.result_rows(trial.results, manage=False)
    broken = autocheck.NOTE_TEXT["build"]
    note = get_text("work.sinov_ishlamadi") if lost or trial.status == Status.FAILED else tr(broken) if trial.build_error else ""
    return {"trial": trial, "waiting": waiting and not lost, "rows": rows, "passed": sum(r["ok"] for r in rows), "total": len(rows),
            "note": note, "build_error": trial.build_error}
