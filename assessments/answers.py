"""Talabaning baholanadigan javobi: matn va kod (muharrirda) hamda fayllar. Dars sahifasida chatdan alohida, uning tepasida yuboriladi.

* Topshiriq javobi — Submission (matni `comment` da), ochiq savolniki — OpenAnswer (`text`). Fayllar ikkalasida ham AnswerFile.
* Baholanguncha javob bitta va uni talaba o'zgartira oladi. O'tolmagan topshiriqqa yangi ish ochiladi, savolda o'sha javob yangilanadi.
* Chatga yozilgan gap, fayl va kod baholanmaydi: u faqat savol. Avval chatdan yuborilgan ishlar saqlanib qolgan (Submission.chat_messages).
"""
import re

from django.db import transaction
from django.utils import timezone
from django.utils.html import escape

from accounts.richtext import html_to_plain, to_html
from community.notify import notify_many
from courses.access import teachers_of
from courses.models import Enrollment
from design.bilingual import lazy_field
from design.texts import lazy_text

from . import codeutils, plagiarism
from .forms import AnswerForm
from .github import parse_repo
from .models import AnswerFile, OpenAnswer, Submission
from .services import process_submission

LINK = re.compile(r"https?://(?:www\.)?github\.com/[^\s<>\"']+", re.I)


def current(kind, item, student):
    """Talabaning oxirgi ishi yoki None."""
    if kind == "assignment":
        return item.submissions.filter(student=student).order_by("-submitted_at", "-id").first()
    return OpenAnswer.objects.filter(question=item, student=student).first()


class Changed(Exception):
    """Forma ochilgandan beri ish baholangan yoki boshqa oynadan yuborilgan."""


def token(work):
    return f"{work.pk}-{work.status}" if work else ""


def base(kind, work):
    """Yangi javob nimaning ustiga yoziladi: tekshirilmagan ish yoki savolning o'sha yagona javobi. Bo'lmasa — None."""
    return work if work and (kind == "question" or work.status == "submitted") else None


def kept_files(kind, work, remove=()):
    old = base(kind, work)
    return [f for f in old.all_files() if not (isinstance(f, AnswerFile) and f.pk in remove)] if old else []


def box(kind, item, work, *, open_, passed=False):
    """Dars sahifasidagi javob qutisi (courses/_answer_box.html). open_ — talaba hozir javob yubora oladi."""
    ctx = {"kind": kind, "item": item, "work": work, "passed": passed, "pending": bool(work and work.status == "submitted"), "form": None}
    if open_ and not passed:
        old = base(kind, work)
        text = (old.comment if kind == "assignment" else old.text) if old else ""
        link = old.github_url if old and kind == "assignment" else ""
        if link and link not in html_to_plain(text):        # GitHub havolasi javob matnida turadi
            text = to_html(text) + f'<p><a href="{escape(link)}">{escape(link)}</a></p>'
        ctx.update(form=AnswerForm(initial={"text": text}, auto_id=f"javob-{kind}-{item.pk}-%s"), token=token(work),
                   old_files=old.files.all() if old else [])
    return ctx


@transaction.atomic
def submit(kind, item, student, html="", files=(), remove=(), seen=None):
    """Javobni yuboradi yoki tekshirilmagan javobni yangilaydi. Bu ishdan o'tilgan bo'lsa — None.

    remove — olib tashlanadigan fayllar id'lari; seen — talaba formani ochgandagi token()."""
    from courses.services import touch

    # ikki marta bosilsa ikkita ish ochilmasin
    Enrollment.objects.select_for_update().filter(course=item.course, student=student).first()
    if seen is not None and seen != token(current(kind, item, student)):
        raise Changed
    work = (_submission if kind == "assignment" else _open_answer)(item, student, html, files, remove)
    if work is not None:
        touch(student, item.course)
    return work


def _files(work, files, remove):
    work.files.filter(pk__in=remove).delete()
    owner = {"submission": work} if isinstance(work, Submission) else {"answer": work}
    for f in files:
        AnswerFile.objects.create(file=f, name=f.name[-255:], size=f.size, **owner)


def _submission(assignment, student, html, files, remove):
    mine = assignment.submissions.filter(student=student)
    if mine.filter(passed=True).exists():
        return None
    sub = mine.select_for_update(of=("self",)).filter(status=Submission.Status.SUBMITTED).first()
    is_new, now, due = sub is None, timezone.now(), assignment.due_at(student)
    if is_new:
        sub = Submission(assignment=assignment, student=student, method=Submission.Method.ANSWER)
    sub.method, sub.comment, sub.github_url = Submission.Method.ANSWER, html, _repo(html)
    sub.is_late = bool(due and now > due)
    if not is_new:
        sub.submitted_at = now               # o'qituvchi ko'rmagan o'zgarish baholanib qolmasin (courses/tasks.py: version)
    sub.save()
    _files(sub, files, remove)
    _measure(sub)
    process_submission(sub, is_new=is_new)
    return sub


def _open_answer(question, student, html, files, remove):
    from courses.services import grading_url

    answer = OpenAnswer.objects.select_for_update(of=("self",)).filter(question=question, student=student).first()
    if answer and answer.passed:
        return None
    is_new = answer is None or answer.status == OpenAnswer.Status.GRADED
    answer = answer or OpenAnswer(question=question, student=student)
    answer.text, answer.submitted_at, answer.status, answer.feedback = html, timezone.now(), OpenAnswer.Status.SUBMITTED, ""
    answer.score = answer.passed = answer.graded_by = answer.graded_at = None
    answer.save()
    _files(answer, files, remove)
    plagiarism.check_work(answer)
    if is_new:
        notify_many(teachers_of(question.course, student), lazy_text("notice.mavzusidagi_savolga_javob_berdi", ism=student.display_name, mavzu=lazy_field(question.topic)),
                    grading_url(question.course, f"question-{question.pk}", student.pk), kind="work")
    return answer


def _repo(html):
    link = LINK.search(html_to_plain(html))
    url = link.group(0).rstrip(".,;:!?)") if link else ""
    return url if parse_repo(url) else ""


def _measure(sub):
    """Plagiat nazorati uchun hajm va xesh. Xesh faqat bitta ZIP yuborilganda: qisqa kod ikki kishida tasodifan bir xil chiqishi mumkin."""
    files = sub.all_files()
    sub.zip_size = (sub.zip_file.size if sub.zip_file else 0) + len(sub.comment.encode()) + sum(f.size for f in files)
    sub.zip_sha256 = ""
    if len(files) == 1 and not sub.zip_file and files[0].extension == "zip" and not codeutils.code_blocks(sub.comment):
        with files[0].file.open("rb") as f:
            sub.zip_sha256 = codeutils.sha256_of(f)
    sub.save(update_fields=["zip_size", "zip_sha256"])
