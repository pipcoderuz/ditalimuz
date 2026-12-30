"""Vaqti kelganda o'zi yuboriladigan xabarlar: muddat eslatmasi va o'qituvchiga haftalik xulosa. Xizmat har 5 daqiqada chaqiradi.

Ikkalasi ham oddiy bildirishnoma: saytdagi qo'ng'iroqchada ham chiqadi, Telegram ulaganlarga u yerga ham boradi.
Kechasi (soat 21 dan 9 gacha) hech kimga yozilmaydi.
"""
from datetime import datetime, time, timedelta

from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone, translation

from accounts.models import User
from analytics.behind import behind_groups, count_students, reason_text
from assessments.models import Assignment, Submission, add_period, extended_dues
from community.notify import notify
from courses import publishing, trash
from courses.access import CourseState
from courses.models import Course, Enrollment
from design.bilingual import lazy_field
from design.language import user_language
from design.texts import get_text, lazy_text

from .models import DeadlineReminder, WeeklySummary

DAY_START, DAY_END, EVENING = 9, 21, time(20)
SUMMARY_LINES = 20
MAX_DAYS = {Assignment.DueUnit.DAY: 1, Assignment.DueUnit.WEEK: 7, Assignment.DueUnit.MONTH: 31}


def run(now=None):
    now = now or timezone.now()
    publishing.open_due(now)
    trash.purge(now)
    if DAY_START <= timezone.localtime(now).hour < DAY_END:
        send_reminders(now)
        send_summaries(now)


# ------------------------------------------------------------------ Muddat eslatmasi
def remind_at(due, start=None):
    """Muddatdan bir kun oldin (muddat ikki kundan qisqa bo'lsa — yarmida). Kechaga to'g'ri kelsa, undan oldingi kechqurun."""
    ahead = min(timedelta(days=1), (due - start) / 2) if start else timedelta(days=1)
    moment = timezone.localtime(due - ahead)
    if DAY_START <= moment.hour < DAY_END:
        return moment
    day = moment.date() - timedelta(days=1 if moment.hour < DAY_START else 0)
    return timezone.make_aware(datetime.combine(day, EVENING))


def _approaching(assignment, now):
    """[(talaba_id, muddat)]: eslatma vaqti kelgan, muddati o'tmagan talabalar."""
    extended = {student_id: due for (student_id, _), due in extended_dues(assignment=assignment).items()}
    for student in User.objects.filter(pk__in=extended):           # muddati uzaytirilganlarga eslatma yangi muddat bo'yicha
        due = assignment.due_at(student)
        if due and remind_at(due) <= now < due:
            yield student.pk, due
    if assignment.due_amount and assignment.topic_id:
        openings = assignment.topic.openings.all()
        oldest = now - timedelta(days=assignment.due_amount * MAX_DAYS[assignment.due_unit])
        if assignment.created_at < oldest:
            openings = openings.filter(opened_at__gte=oldest)
        for student_id, opened_at in openings.exclude(student__in=extended).values_list("student", "opened_at"):
            start = max(opened_at, assignment.created_at)
            due = add_period(start, assignment.due_amount, assignment.due_unit)       # Assignment.due_at() bilan bir xil
            if remind_at(due, start) <= now < due:
                yield student_id, due
        return
    due = assignment.due_at(None)
    if due and remind_at(due) <= now < due:
        for student_id in Enrollment.objects.current().filter(course=assignment.course_id).exclude(student__in=extended).values_list("student", flat=True):
            yield student_id, due


def send_reminders(now):
    assignments = Assignment.objects.live().filter(course__is_published=True).select_related("course", "module", "topic__module")
    for assignment in assignments:
        found = dict(_approaching(assignment, now))
        if not found:
            continue
        skip = set(Submission.objects.filter(Q(status=Submission.Status.SUBMITTED) | Q(passed=True), assignment=assignment).values_list("student", flat=True))
        skip |= {sid for sid, due in DeadlineReminder.objects.filter(assignment=assignment).values_list("student", "due_at") if found.get(sid) == due}
        students = User.objects.filter(
            pk__in=set(found) - skip, role=User.Role.STUDENT, is_active=True,
            enrollments__in=Enrollment.objects.current().filter(course=assignment.course_id, status=Enrollment.Status.ACTIVE))
        for student in students:
            state = CourseState(student, assignment.course)
            if not state.can_act or not state.assignment_access(assignment):          # yopiq topshiriqni baribir yubora olmaydi
                continue
            due = found[student.pk]
            url = f"{assignment.topic.get_absolute_url()}#topshiriq-assignment-{assignment.pk}" if assignment.topic_id else assignment.get_absolute_url()
            with transaction.atomic():
                _, new = DeadlineReminder.objects.get_or_create(student=student, assignment=assignment, due_at=due)
                if new:
                    notify(student, lazy_text("notice.muddat_yaqin", topshiriq=lazy_field(assignment), kurs=lazy_field(assignment.course),
                                              muddat=f"{timezone.localtime(due):%d.%m.%Y %H:%M}"), url, kind="reminder")


# ------------------------------------------------------------------ Haftalik xulosa
def send_summaries(now):
    """Dushanba kuni. Xizmat o'sha kuni ishlamagan bo'lsa — chorshanbagacha."""
    today = timezone.localtime(now).date()
    if today.weekday() > 2:
        return
    week = today - timedelta(days=today.weekday())
    teaching = Q(courses_taught__isnull=False) | Q(courses_shared__isnull=False)
    teachers = User.objects.filter(teaching, role__in=[User.Role.TEACHER, User.Role.ADMIN], is_active=True, approval_status="approved").distinct()
    for teacher in teachers.exclude(pk__in=WeeklySummary.objects.filter(week=week).values("teacher")):
        # administrator hamma kursni emas, o'zi dars beradiganlarini oladi
        groups = behind_groups(teacher, Course.objects.filter(Q(teacher=teacher) | Q(co_teachers=teacher)).distinct())
        with transaction.atomic():
            _, new = WeeklySummary.objects.get_or_create(teacher=teacher, week=week)
            if new and groups:
                n = count_students(groups)
                notify(teacher, lazy_text("notice.haftalik_xulosa", soni=n, n=n), reverse("analytics:behind"), kind="weekly", details=summary_text(teacher, groups))


def summary_text(teacher, groups):
    """Telegram'dagi to'liq ro'yxat."""
    with translation.override(user_language(teacher)):
        n = count_students(groups)
        lines, left = ["📋 " + get_text("notice.haftalik_xulosa", soni=n, n=n)], SUMMARY_LINES
        hidden = 0
        for g in groups:
            shown = g["rows"][:max(left, 0)]
            left, hidden = left - len(shown), hidden + len(g["rows"]) - len(shown)
            if shown:
                lines += ["", f"«{g['course'].title}»"]
                lines += [f"• {r['student'].display_name[:60]}: {'; '.join(reason_text(x)[:120] for x in r['reasons'][:2])}" for r in shown]
        if hidden:
            lines += ["", get_text("telegram.and_more", soni=hidden, n=hidden)]
    return "\n".join(lines)
