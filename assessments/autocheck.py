"""Kod topshiriqlarini testlar bilan avtomatik baholash.

O'qituvchi topshiriqqa testlar yozadi: kiritiladigan ma'lumot va kutilgan natija. Talaba ishi yuborilganda navbatga qo'yiladi (enqueue),
alohida jarayon (manage.py run_code_checks) uni ajratilgan muhitda (sandbox.py) ishga tushirib, o'tgan testlar vazniga qarab ball beradi.

* Ball rubrika mezonlariga vazniga mos taqsimlanadi. Avtomatik bahoda graded_by bo'sh turadi.
* O'qituvchi qo'ygan baho hech qachon avtomatik almashtirilmaydi.
* Kodni ishga tushirib bo'lmasa (asosiy fayl topilmadi, tekshiruvchi buzildi) ish o'qituvchiga qoladi, baho qo'yilmaydi.
"""
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from design.texts import tr

from . import codeutils, sandbox
from .grading import normalize
from .models import CodeCheck, CodeRun, CodeRunner, Submission

DELAY = timedelta(seconds=15)           # talaba fayllarni ketma-ket yuborishi mumkin: oxirgisidan keyin shuncha kutiladi
STALE = timedelta(minutes=15)
MAX_TRIES = 3
MAX_TIMEOUTS = 3                        # cheksiz sikl hamma testda navbatni band qilmasin
KEEP = 2000                             # sahifada ko'rsatish uchun saqlanadigan chiqish uzunligi


# ------------------------------------------------------------------ Navbat
def active_check(assignment):
    check = CodeCheck.objects.filter(assignment=assignment, enabled=True).first()
    return check if check and check.tests.exists() else None


def enqueue(sub, now=False):
    if not active_check(sub.assignment):
        return None
    at = timezone.now() - (DELAY if now else timedelta())
    run, _ = CodeRun.objects.update_or_create(submission=sub, defaults={
        "status": CodeRun.Status.QUEUED, "queued_at": at, "tries": 0, "note": "", "results": [], "percent": None, "build_error": "", "finished_at": None,
    })
    return run


def enqueue_all(submissions):
    """Berilgan ishlardan har talabaning oxirgisi, o'qituvchi o'zi baholaganidan tashqari. Testlar o'zgarganda ishlatiladi."""
    latest = {}
    for sub in submissions.select_related("assignment").order_by("submitted_at", "id"):
        latest[sub.student_id] = sub
    return sum(1 for sub in latest.values() if can_replace(sub) and enqueue(sub, now=True))


def can_replace(sub):
    return sub.status == Submission.Status.SUBMITTED or sub.graded_by_id is None and hasattr(sub, "code_run")


def claim():
    """Navbatdagi ish yoki None. Bir nechta tekshiruvchi bo'lsa ham bitta ishni faqat bittasi oladi."""
    now = timezone.now()
    CodeRun.objects.filter(status=CodeRun.Status.RUNNING, started_at__lt=now - STALE).update(status=CodeRun.Status.QUEUED)
    for run in CodeRun.objects.filter(status=CodeRun.Status.QUEUED, queued_at__lte=now - DELAY).order_by("queued_at", "id")[:5]:
        if CodeRun.objects.filter(pk=run.pk, status=CodeRun.Status.QUEUED, queued_at=run.queued_at).update(
                status=CodeRun.Status.RUNNING, started_at=now, tries=run.tries + 1):
            run.refresh_from_db()
            return run
    return None


# ------------------------------------------------------------------ Tekshirish
def find_entry(language, sources):
    """Ishga tushiriladigan fayl: main.*, bo'lmasa yagona mos fayl. Kod xabari bo'lsa — oxirgisi. Aniqlab bo'lmasa None."""
    lang = sandbox.LANGUAGES[language]
    files = {p: t for p, t in sources if p.lower().endswith(lang.extensions)}
    if language in ("java", "cpp"):
        pattern = r"\bstatic\s+(?:\w+\s+)*void\s+main\s*\(" if language == "java" else r"\bmain\s*\("
        with_main = [p for p, t in files.items() if re.search(pattern, t)]
        if with_main:
            return min(with_main, key=lambda p: (p.count("/"), p))
    main = [p for p in files if p.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower() in ("main", "index", "app")]
    if main:
        return min(main, key=lambda p: (p.count("/"), "main" not in p.lower(), p))
    return next(iter(files)) if len(files) == 1 else None


def prepare(language, sub):
    return prepare_sources(language, codeutils.submission_sources(sub), sub.method == "answer")


def prepare_sources(language, items, joined):
    """({yo'l: matn}, asosiy fayl). Faylsiz yozilgan kod (kod-1.txt) tilning o'z kengaytmasini oladi. joined — hamma kod bloki bitta dastur."""
    ext = sandbox.LANGUAGES[language].extensions[0]
    sources, messages = [], []
    for path, text in items:
        if typed := codeutils.TYPED_CODE.match(path):
            messages.append((int(typed.group(1)), text))
        else:
            sources.append((path, text))
    entry = find_entry(language, sources)
    if entry is None and messages:
        # javobdagi kod bloklari bitta dastur; eski chat ishlarida esa oxirgi xabar hisobga olinadi
        text = "\n\n".join(t for _, t in messages) if joined else max(messages)[1]
        name = re.search(r"\bpublic\s+(?:final\s+)?class\s+(\w+)", text) if language == "java" else None
        name = name or (re.search(r"\bclass\s+(\w+)", text) if language == "java" else None)
        entry = f"{name.group(1) if name else 'main'}{ext}"
        sources = [row for row in sources if row[0] != entry] + [(entry, text)]
    return dict(sources), entry


def check_code(check, files, entry, beat=lambda: None, tests=None):
    """(foiz, natijalar, yig'ish xatosi). tests berilmasa — hamma testlar."""
    tests, results, timeouts = list(check.tests.all()) if tests is None else tests, [], 0
    with sandbox.Program(check.language, files, entry) as program:
        broken = program.build()
        if broken:
            return 0, [], (broken.err or broken.status)[:KEEP]
        for test in tests:
            beat()
            row = {"open": test.is_open, "stdin": test.stdin[:KEEP], "code": test.code[:KEEP], "expected": test.expected[:KEEP], "weight": test.weight,
                   "ok": False, "out": "", "err": "", "ms": 0}
            if timeouts >= MAX_TIMEOUTS:
                row["status"] = "skipped"
            else:
                got = program.run(test.stdin, test.code, check.time_limit)
                row.update(status=got.status, out=got.out[:KEEP], err=got.err[-KEEP:], ms=got.ms)
                if got.status == "ok" and normalize(got.out) != normalize(test.expected):
                    row["status"] = "wrong"
                row["ok"] = row["status"] == "ok"
                timeouts += got.status == "timeout"
            results.append(row)
    total = sum(t.weight for t in tests)
    return (round(sum(r["weight"] for r in results if r["ok"]) / total * 100, 1) if total else 0), results, ""


def process(run, beat=lambda: None):
    """Bitta ishni tekshiradi va natijani saqlaydi."""
    sub = run.submission
    check = active_check(sub.assignment)
    if check is None:
        return finish(run, None, note="off")
    files, entry = prepare(check.language, sub)
    if entry is None:
        return finish(run, None, note="entry")
    percent, results, build_error = check_code(check, files, entry, beat)
    return finish(run, percent, results, "build" if build_error else "", build_error, publish=check.auto_publish)


def give_up(run):
    """Tekshirish o'zi buzildi: bir necha marta qayta uriniladi, keyin ish o'qituvchiga qoladi."""
    if run.tries >= MAX_TRIES:
        return finish(run, None, note="sandbox")
    CodeRun.objects.filter(pk=run.pk, status=CodeRun.Status.RUNNING, queued_at=run.queued_at).update(status=CodeRun.Status.QUEUED)
    return False


def finish(run, percent, results=(), note="", build_error="", publish=False):
    with transaction.atomic():
        sub = Submission.objects.select_for_update(of=("self",)).get(pk=run.submission_id)
        saved = CodeRun.objects.filter(pk=run.pk, status=CodeRun.Status.RUNNING, queued_at=run.queued_at).update(
            status=CodeRun.Status.FAILED if percent is None else CodeRun.Status.DONE, percent=percent, results=list(results), note=note,
            build_error=build_error, finished_at=timezone.now())
        if not saved:                               # tekshirish paytida talaba yana fayl qo'shgan: yangisi navbatda turibdi
            return False
        if percent is not None and publish and can_replace(sub):
            apply_grade(sub, None, percent)
    return True


def suggested_score(sub, percent):
    return int(sub.assignment.max_score * percent / 100 + 0.5)


def suggested_scores(sub, percent):
    """[(mezon, ball)]"""
    from .services import split_by_criteria

    criteria = list(sub.assignment.criteria.all())
    return list(zip(criteria, split_by_criteria(criteria, suggested_score(sub, percent))))


def apply_grade(sub, grader, percent):
    from .services import grade_submission

    scores = [(c, score, None) for c, score in suggested_scores(sub, percent)]
    if scores:
        grade_submission(sub, grader, scores, sub.teacher_comment)


# ------------------------------------------------------------------ Ko'rsatish
STATUS_TEXT = {
    "ok": "To'g'ri", "wrong": "Natija boshqacha", "error": "Dastur xato bilan to'xtadi", "timeout": "Vaqt tugadi",
    "output": "Juda ko'p ma'lumot chiqardi", "skipped": "Ishga tushirilmadi",
}
NOTE_TEXT = {
    "entry": "Ishga tushiriladigan fayl topilmadi, ishni o'qituvchi tekshiradi. Asosiy fayl main nomi bilan bo'lsin (masalan, main.py).",
    "off": "Avtomatik tekshirish o'chirilgan, ishni o'qituvchi tekshiradi.",
    "sandbox": "Avtomatik tekshirib bo'lmadi, ishni o'qituvchi tekshiradi.",
    "build": "Dastur yig'ilmadi (kompilyatsiya xatosi).",
}


def result_rows(results, manage):
    """Test natijalari sahifa uchun. Yopiq testning ma'lumoti talabaga berilmaydi."""
    rows = []
    for n, r in enumerate(results, start=1):
        label = STATUS_TEXT[r["status"]]
        row = {"n": n, "ok": r["ok"], "status": tr(label), "ms": r["ms"], "open": r["open"]}
        if manage or r["open"]:
            row.update(details=True, stdin=r["stdin"], code=r["code"], expected=r["expected"], out=r["out"], err=r["err"])
        rows.append(row)
    return rows


def run_context(sub, manage):
    """Yuborilgan ish sahifasidagi «Avtomatik tekshirish» bloki."""
    run = CodeRun.objects.filter(submission=sub).first()
    if run is None:
        return None
    rows = result_rows(run.results, manage)
    done = run.status == CodeRun.Status.DONE
    return {
        "waiting": run.status in (CodeRun.Status.QUEUED, CodeRun.Status.RUNNING), "done": done, "rows": rows,
        "passed": sum(r["ok"] for r in rows), "total": len(rows), "build_error": run.build_error, "note": tr(NOTE_TEXT[run.note]) if run.note else "",
        "score": suggested_score(sub, run.percent) if done else None, "max": sub.assignment.max_score,
        "suggested": done and manage and sub.status == Submission.Status.SUBMITTED,
        "automatic": done and sub.status == Submission.Status.GRADED and sub.graded_by_id is None,
    }


def runner_state(language=""):
    """O'qituvchi sahifasi uchun: ok, off (tekshiruvchi ishlamayapti), language (serverda bu til yo'q)."""
    runner = CodeRunner.objects.first()
    if runner is None or runner.seen_at < timezone.now() - timedelta(minutes=2):
        return "off"
    return "language" if language and language not in runner.languages else "ok"
