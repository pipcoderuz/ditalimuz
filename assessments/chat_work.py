"""Topshiriq chatidan yuborilgan ish: talaba fayl, kod yoki GitHub havolasini chatga yozadi, alohida topshirish formasi yo'q.

* Topshiriq: fayl, kod va GitHub havolasi tekshirilmagan bitta ishga yig'iladi. Oddiy gap ish emas — u suhbat.
* Ochiq savol: birinchi yozgani javob bo'ladi, baholanguncha keyingilari unga qo'shiladi.
* O'tilgan yoki kurs yopilgan bo'lsa, xabar faqat suhbat bo'lib qoladi.
* Talaba faqat oddiy gap yozgan bo'lsa ham o'qituvchi baholay oladi: ish shu payt chatdan yig'iladi (work_from_chat).
"""
import hashlib
import re

from django.utils.html import escape

from accounts.richtext import code_to_html, plain_to_html
from community.chat import ITEM_FIELDS
from community.models import ChatMessage, ChatRoom
from community.notify import notify_many
from courses.access import teachers_of
from design.texts import lazy_text

from . import codeutils, plagiarism
from .github import parse_repo
from .models import OpenAnswer, Submission
from .services import process_submission

LINK = re.compile(r"https?://(?:www\.)?github\.com/[^\s<>\"']+", re.I)


def _repo(text):
    link = LINK.search(text)
    url = link.group(0).rstrip(".,;:!?)") if link else ""
    return url if parse_repo(url) else ""


def message_html(msg):
    """Xabar o'qituvchining «Javoblar» sahifasida ko'rinadigan holda."""
    files = "".join(f'<p>📎 <a href="{a.get_absolute_url()}">{escape(a.name)}</a></p>' for a in msg.attachments.all())
    return (code_to_html(msg.body, "") if msg.is_code else plain_to_html(msg.body)) + files


def record_work(msg):
    """Xabar talaba ishining qismi bo'lsa, ishni yaratadi yoki to'ldiradi. chat.send_message tranzaksiyasi ichida chaqiriladi."""
    from courses.access import CourseState
    from courses.services import touch

    room, student = msg.room, msg.sender
    item = room.assignment or room.open_question
    if room.kind != ChatRoom.Kind.ITEM or item is None or student.pk != room.student_id:
        return
    state = CourseState(student, item.course)
    if not state.can_act or not state.topic_access(item.topic):
        return
    ChatRoom.objects.select_for_update().get(pk=room.pk)      # bir vaqtda kelgan ikki xabar ikkita ish ochmasin
    solid = bool(msg.is_code or msg.attachments.all() or _repo(msg.body))
    recorded = _to_submission(item, msg, solid) if room.assignment_id else _to_answer(item, msg, solid)
    msg.recorded = recorded              # talaba sahifasida «tekshirilmoqda» belgisi darhol chiqadi
    if recorded:
        touch(student, item.course)


def _to_submission(assignment, msg, solid):
    mine = assignment.submissions.filter(student=msg.sender)
    if not solid or mine.filter(passed=True).exists():
        return False
    sub = mine.filter(status=Submission.Status.SUBMITTED).first()
    is_new = sub is None
    if is_new:
        sub = Submission(assignment=assignment, student=msg.sender, method=Submission.Method.CHAT)
    due = assignment.due_at(msg.sender)
    sub.is_late = sub.is_late or bool(due and msg.created_at > due)
    sub.github_url = _repo(msg.body) or sub.github_url
    if not is_new:
        sub.submitted_at = msg.created_at        # o'qituvchi ko'rmagan qo'shimcha baholanib qolmasin (courses/tasks.py: version)
    sub.save()
    msg.submission = sub
    msg.save(update_fields=["submission"])
    measure(sub)
    process_submission(sub, is_new=is_new)
    return True


def _to_answer(question, msg, solid):
    from courses.services import grading_url

    answer = OpenAnswer.objects.filter(question=question, student=msg.sender).first()
    if answer and (answer.passed or (answer.status == OpenAnswer.Status.GRADED and not solid)):
        return False
    is_new = answer is None or answer.status == OpenAnswer.Status.GRADED
    if answer is None:
        answer = OpenAnswer(question=question, student=msg.sender)
    if is_new:
        answer.text, answer.status, answer.feedback = "", OpenAnswer.Status.SUBMITTED, ""
        answer.score = answer.passed = answer.graded_by = answer.graded_at = None
    answer.text += message_html(msg)
    answer.save()
    plagiarism.check_work(answer)
    if is_new:
        notify_many(teachers_of(question.course, msg.sender), lazy_text("notice.mavzusidagi_savolga_javob_berdi", ism=msg.sender.display_name, mavzu=question.topic.title),
                    grading_url(question.course, f"question-{question.pk}", msg.sender_id))
    return True


def measure(sub):
    """Plagiat nazorati uchun hajm va xesh. Xesh faqat bitta ZIP yuborilganda: qisqa kod ikki kishida tasodifan bir xil chiqishi mumkin."""
    size, files, codes = sub.zip_file.size if sub.zip_file else 0, [], 0
    for msg in sub.chat_messages.prefetch_related("attachments"):
        files += msg.attachments.all()
        codes += msg.is_code
        size += len(msg.body.encode()) if msg.is_code else 0
    sub.zip_size = size + sum(a.size for a in files)
    sub.zip_sha256 = ""
    if len(files) == 1 and not codes and not sub.zip_file and files[0].extension == "zip":
        with files[0].file.open("rb") as f:
            sub.zip_sha256 = codeutils.sha256_of(f)
    sub.save(update_fields=["zip_size", "zip_sha256"])


def student_messages(kind, item, student):
    room = {f"room__{ITEM_FIELDS[kind]}": item}
    return ChatMessage.objects.filter(sender=student, room__student=student, room__kind=ChatRoom.Kind.ITEM, **room).order_by("id")


def work_from_chat(kind, item, student):
    """Fayl va kodsiz, faqat matn yozgan talabaning ishi — o'qituvchi yulduz qo'yganda yaratiladi."""
    messages = list(student_messages(kind, item, student))
    html = "".join(message_html(m) for m in messages)
    if kind != "assignment":
        answer = OpenAnswer.objects.create(question=item, student=student, text=html)
        plagiarism.check_work(answer)
        return answer
    due = item.due_at(student)
    sub = Submission.objects.create(assignment=item, student=student, method=Submission.Method.CHAT, comment=html,
                                    is_late=bool(due and messages[0].created_at > due))
    ChatMessage.objects.filter(pk__in=[m.pk for m in messages]).update(submission=sub)
    plagiarism.check_work(sub)
    return sub

