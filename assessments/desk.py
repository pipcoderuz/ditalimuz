"""Baholash bo'limi (/baholash/): hamma kurslarning ishlari bitta navbatda, talabalar savollari esa alohida ro'yxatda.

Kutayotgan ishlar yuborilgan sanasi bo'yicha tepada turadi (eng ko'p kutgani birinchi), baholanganlari pastga tushadi.
Chap menyudagi kurslar — filtr: tanlansa (/baholash/<kurs>/), faqat shu kursning ishlari qoladi. Hammasi manzilda turadi, sahifani assets/src/desk.js
yangilamasdan almashtiradi:

  ?b=navbat|savollar
  &ish=assignment-7&talaba=3   ochilgan ish
  &holat=kutmoqda|baholangan|testlar (oxirgisi faqat kurs tanlanganda)   &q=ism   &n=100 (ko'rsatiladigan qatorlar soni)

Test avtomatik baholanadi, shuning uchun navbatga kirmaydi — natijalari alohida filtrda. Bahoni kursni boshqaradigan
o'qituvchi yoki administrator qo'yadi, savollar chat javobgarlariga ko'rinadi. Kim qaysi talabani ko'rishi courses/access.py da hal bo'ladi.
"""
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Max, OuterRef, Q, Subquery, prefetch_related_objects
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.permissions import teacher_required
from accounts.richtext import excerpt
from community import chat
from community.models import ChatMessage, ChatRoom
from courses.access import only_visible, visible_enrollments
from courses.models import Course
from courses.tasks import best_attempts, can_answer, review_context, work_result, work_view
from design.texts import get_text

from .sessions import close_expired
from .models import Attempt, OpenAnswer, Quiz, Submission

PAGE = 50
ICONS = {"quiz": "📝", "assignment": "💻", "question": "❓"}
STATES = {"kutmoqda": "pending", "baholangan": "graded"}


# ------------------------------------------------------------------ Kurslar va ishlar
def _courses(user):
    mine = Q(pk__in=Course.objects.managed_by(user).values("pk"))
    if chat.chat_enabled():
        mine |= Q(pk__in=chat.responder_course_ids(user))
    return Course.objects.filter(mine)


def _title(kind, item):
    return excerpt(item.text, 14) if kind == "question" else item.title


def _by_name(rows, q):
    """Ism, familiya yoki login bo'yicha: har bir so'z topilishi kerak."""
    for word in q.split():
        rows = rows.filter(Q(student__first_name__icontains=word) | Q(student__last_name__icontains=word) | Q(student__username__icontains=word))
    return rows


def _works(user, course=None):
    """[(turi, ishlar)] — foydalanuvchi baholaydigan ishlar. Topshiriqda talabaning oxirgi yuborgani olinadi."""
    managed = Course.objects.managed_by(user)
    if course:
        managed = managed.filter(pk=course.pk)
    latest = Submission.objects.filter(assignment=OuterRef("assignment"), student=OuterRef("student")).order_by("-submitted_at", "-id").values("pk")[:1]
    subs = Submission.objects.filter(assignment__course__in=managed.values("pk"), pk=Subquery(latest))
    answers = OpenAnswer.objects.filter(question__course__in=managed.values("pk"))
    return [("assignment", only_visible(subs, user, "assignment__course")), ("question", only_visible(answers, user, "question__course"))]


def pending_count(user):
    """Bosh sahifadagi son: tekshirishni kutayotgan hamma ishlar."""
    return sum(rows.filter(status="submitted").count() for _, rows in _works(user))


# ------------------------------------------------------------------ Ro'yxat qatorlari
def _row(kind, work):
    item = getattr(work, kind)
    return {"key": f"{kind}-{item.pk}", "student": work.student, "course": item.course, "icon": ICONS[kind], "title": _title(kind, item),
            "at": work.submitted_at, "late": getattr(work, "is_late", False), "unread": 0, **work_result(kind, work, item)}


def _pending(works, limit):
    """Kutayotganlar, eng ko'p kutgani birinchi."""
    rows = [_row(kind, w) for kind, found in works
            for w in found.filter(status="submitted").select_related("student", f"{kind}__course").order_by("submitted_at", "pk")[:limit]]
    return sorted(rows, key=lambda r: r["at"])[:limit]


def _graded(works, limit):
    """Baholanganlar, oxirgi baholangani birinchi."""
    if limit <= 0:
        return []
    found = [(w.done, _row(kind, w)) for kind, rows in works
             for w in rows.filter(status="graded").annotate(done=Coalesce("graded_at", "submitted_at"))
             .select_related("student", f"{kind}__course").order_by("-done", "-pk")[:limit]]
    return [row for _, row in sorted(found, key=lambda x: x[0], reverse=True)[:limit]]


def _attempts(user, course):
    """Kurs testlariga topshirilgan urinishlar (kirish testi kirmaydi), foydalanuvchi ko'radigan talabalarniki."""
    if not course.can_manage(user):
        return Attempt.objects.none()
    return Attempt.objects.filter(quiz__in=course.quizzes.exclude(kind=Quiz.Kind.PRETEST), student__in=visible_enrollments(user).filter(course=course).values("student"))


def _quiz_rows(attempts, limit):
    """Har bir talabaning har testdagi eng yaxshi natijasi, oxirgi topshirilgani birinchi."""
    best = sorted(best_attempts(attempts.values("quiz"), pk__in=attempts.values("pk")).values(), key=lambda at: (at.submitted_at, at.pk), reverse=True)[:limit]
    prefetch_related_objects(best, "student", "quiz__course")
    return [_row("quiz", at) for at in best]


# ------------------------------------------------------------------ Savollar (chatlar)
def _rooms(user, courses):
    """Xabar yozilgan topshiriq chatlari hamda ulardagi o'qilmagan xabarlar: (xonalar, {xona_id: soni}).

    O'qilmaganlar faqat chat javobgariga hisoblanadi: nazorat qiladigan admin ro'yxatida boshqa o'qituvchi javob beradigan
    savollar yig'ilib qolmasin."""
    if not chat.chat_enabled():
        return ChatRoom.objects.none(), {}
    rooms = only_visible(chat.answered_rooms(user).filter(course__in=courses), user, "course")
    own = only_visible(chat.participant_rooms(user).filter(course__in=courses), user, "course")
    return rooms.annotate(last=Max("messages__id")).filter(last__isnull=False), chat.unread_by_room(user, own.values("pk"))


def _talks(rooms, unread, q, limit):
    """Savollar ro'yxati: o'qilmaganlari tepada, keyin oxirgi yozilganlari. (qatorlar, jami)"""
    order = sorted(_by_name(rooms, q).values_list("pk", "last"), key=lambda r: (r[0] not in unread, -r[1]))
    page = dict(order[:limit])
    found = ChatRoom.objects.select_related("student", "course", "quiz", "assignment", "open_question").in_bulk(page)
    last = ChatMessage.objects.prefetch_related("attachments").in_bulk(page.values())
    rows = []
    for pk, message_id in page.items():
        room, message = found[pk], last[message_id]
        kind = room.item_key.partition("-")[0]
        rows.append({"key": room.item_key, "student": room.student, "course": room.course, "at": message.created_at, "status": "none",
                     "icon": ICONS[kind], "title": _title(kind, room.item),
                     "text": chat.preview(message)[:120], "unread": unread.get(pk, 0)})
    return rows, len(order)


# ------------------------------------------------------------------ Chap menyu
def _pending_by_course(works):
    """{kurs_id: kutayotgan ishlar soni}"""
    out = {}
    for kind, rows in works:
        for value, n in rows.filter(status="submitted").order_by().values_list(f"{kind}__course").annotate(n=Count("pk")):
            out[value] = out.get(value, 0) + n
    return out


def _course_links(courses, pending, asked, section):
    """Kurs bo'yicha filtr: barcha kurslar, keyin har biri (ishi borlari tepada). Ochiq turgan bo'lim o'zgarmaydi."""
    query = "?b=savollar" if section == "savollar" else ""
    links = [{"key": c.pk, "url": reverse("assessments:desk_course", args=[c.slug]) + query, "title": c.title, "icon": "📚",
              "pending": pending.get(c.pk, 0), "unread": asked.get(c.pk, 0)} for c in courses]
    return [{"key": None, "url": reverse("assessments:desk") + query, "title": get_text("talk.barcha_kurslar"), "icon": "🗂️", "pending": 0, "unread": 0},
            *sorted(links, key=lambda x: (not x["pending"], not x["unread"]))]


# ------------------------------------------------------------------ Ochilgan ish
def _open_work(request, key, student_id, course=None):
    """Ochilgan ish. Yonidagi chat ochilishi bilan o'qilgan hisoblanadi, shuning uchun ro'yxatdan oldin chaqiriladi."""
    if not key:
        return None
    kind, _, pk = key.partition("-")
    if not (student_id.isdecimal() and pk.isdecimal()):
        raise Http404
    ctx = work_view(request, review_context(request, kind, pk, student_id))
    ctx["work_course"] = ctx["item"].course
    if course and ctx["work_course"].pk != course.pk:
        raise Http404
    if ctx["room"]:
        chat.mark_read(request.user, ctx["room"])
    return {**ctx, "open_key": key}


def _next(rows, opened):
    """Navbatda ochilgan ishdan keyingi kutayotgan ish; oxiriga yetsa — boshidan (o'tkazib yuborilganlari qolgan bo'lishi mumkin)."""
    if opened is None:
        return rows[0] if rows else None
    rest = [r for r in rows if (r["key"], r["student"].pk) != (opened["open_key"], opened["student"].pk)]
    here = getattr(opened.get("work"), "submitted_at", None)
    return next((r for r in rest if here and r["at"] >= here), rest[0] if rest else None)


# ------------------------------------------------------------------ Sahifa
@teacher_required
def desk(request):
    courses = list(_courses(request.user).order_by("title"))
    if len(courses) == 1:
        query = request.GET.urlencode()
        return redirect(reverse("assessments:desk_course", args=[courses[0].slug]) + (f"?{query}" if query else ""))
    return _page(request, courses)


@teacher_required
def desk_course(request, slug):
    course = get_object_or_404(Course.objects.select_related("teacher"), slug=slug)
    if not (course.can_manage(request.user) or can_answer(request.user, course)):
        raise PermissionDenied
    return _page(request, [course], course)


def _page(request, courses, course=None):
    """courses — ko'rsatiladigan kurslar; course — filtrda tanlangani (bo'sh bo'lsa hammasi)."""
    close_expired(quiz__course__in=courses)
    user, params = request.user, request.GET
    opened = _open_work(request, params.get("ish", ""), params.get("talaba", ""), course)
    mine = list(_courses(user).order_by("title")) if course else courses
    if course and course not in mine:
        mine.append(course)
    works = _works(user, course)
    rooms, unread = _rooms(user, mine)
    asked = {}                                    # {kurs_id: o'qilmagan xabarlar}
    asked_rooms = ChatRoom.objects.in_bulk(unread) if unread else {}
    for pk, room in asked_rooms.items():
        asked[room.course_id] = asked.get(room.course_id, 0) + unread[pk]
    if course:
        rooms, unread = rooms.filter(course=course), {pk: unread[pk] for pk, room in asked_rooms.items() if room.course_id == course.pk}

    # ---------- chap menyu ----------
    pending_by = _pending_by_course(_works(user) if len(mine) > 1 else works)
    waiting_all = sum(pending_by.values()) if course is None else pending_by.get(course.pk, 0)
    top = [{"key": "navbat", "url": "?b=navbat", "title": get_text("desk.navbat"), "icon": "📥", "pending": waiting_all, "unread": 0}]
    if can_answer(user, course) if course else chat.chat_enabled():
        top.append({"key": "savollar", "url": "?b=savollar", "title": get_text("desk.savollar"), "icon": "💬", "pending": 0, "unread": sum(unread.values())})
    section = next((x for x in top if x["key"] == params.get("b")), top[0])
    name = section["key"]

    # ---------- ro'yxat ----------
    q, status = params.get("q", "").strip(), params.get("holat", "") if name == "navbat" else ""
    if not status and opened and opened["kind"] == "quiz":
        status = "testlar"                        # bo'limi yozilmagan havoladan ochilgan test natijasi o'z ro'yxatida turadi
    if status not in STATES and not (status == "testlar" and course):
        status = ""

    def url(base="", **extra):
        given = {"b": name, "holat": status, "q": q, **extra}
        return base + "?" + urlencode({k: v for k, v in given.items() if v})

    limit = int(n) if (n := params.get("n", "")).isdecimal() else PAGE
    chips, upcoming = [], None
    if name == "savollar":
        rows, total = _talks(rooms, unread, q, limit)
        groups = [{"title": "", "rows": rows}]
        upcoming = next((r for r in rows if r["unread"] and not _is_open(r, opened)), None)
    else:
        shown = [(kind, _by_name(found, q)) for kind, found in works]
        attempts = _by_name(_attempts(user, course), q) if course else None
        waiting = sum(found.filter(status="submitted").count() for _, found in shown)
        done = sum(found.filter(status="graded").count() for _, found in shown)
        tests = attempts.order_by().values("quiz", "student").distinct().count() if course else 0
        options = [("", "desk.hammasi", waiting + done), ("kutmoqda", "desk.kutmoqda", waiting), ("baholangan", "desk.baholangan", done)]
        if tests or status == "testlar":          # test o'zi baholanadi, shuning uchun navbatga aralashmaydi
            options.append(("testlar", "desk.testlar", tests))
        chips = [{"label": get_text(label), "n": n, "url": url(holat=value), "active": value == status} for value, label, n in options]
        queue = _pending(shown, limit)
        upcoming = _next(queue, opened)
        if status == "testlar":
            rows, total = _quiz_rows(attempts, limit), tests
            groups = [{"title": "", "rows": rows}]
        else:
            pending = queue if status != "baholangan" else []
            graded = _graded(shown, limit - len(pending)) if status != "kutmoqda" else []
            groups = [{"title": get_text("desk.kutmoqda"), "rows": pending}, {"title": get_text("desk.baholangan"), "rows": graded}]
            rows, total = pending + graded, {"": waiting + done, "kutmoqda": waiting, "baholangan": done}[status]
        own = {(asked_rooms[pk].item_key, asked_rooms[pk].student_id): n for pk, n in unread.items()}
        for r in rows:
            r["unread"] = own.get((r["key"], r["student"].pk), 0)
    for r in rows:
        r["active"], r["url"] = _is_open(r, opened), url(ish=r["key"], talaba=r["student"].pk)

    following = "" if status == "testlar" else status      # test natijasidan keyingi ish navbatdagi ish bo'ladi
    ctx = {
        "course": course, "top": top, "section": section, "groups": [g for g in groups if g["rows"]], "rows": rows,
        "course_links": _course_links(mine, pending_by, asked, name) if len(mine) > 1 else [], "chips": chips, "q": q, "status": status, "list_url": url(),
        "next_url": url(ish=upcoming["key"], talaba=upcoming["student"].pk, holat=following) if upcoming else _elsewhere(user, course, name, opened, works, rooms, unread),
        "more_url": url(n=limit + PAGE, ish=params.get("ish", ""), talaba=params.get("talaba", "")) if total > len(rows) else "",
        "opened": bool(opened),
    }
    return render(request, "assessments/desk.html", {**(opened or {}), **ctx})


def _is_open(row, opened):
    return bool(opened) and (row["key"], row["student"].pk) == (opened["open_key"], opened["student"].pk)


def _elsewhere(user, course, section, opened, works, rooms, unread):
    """Ro'yxatda kutayotgan ish qolmadi: shu kursning navbati, keyin boshqa kurslar, keyin javobsiz savollar."""
    def link(base, name, row):
        return f"{base}?" + urlencode({"b": name, "ish": row["key"], "talaba": row["student"].pk})

    if row := (_next(_pending(works, PAGE), opened) if section != "navbat" else None):
        return link("", "navbat", row)
    if course and (row := _next(_pending(_works(user), PAGE), opened)):
        return link(reverse("assessments:desk"), "navbat", row)
    if unread and section != "savollar":
        row = next((r for r in _talks(rooms, unread, "", 2)[0] if r["unread"] and not _is_open(r, opened)), None)
        return link("", "savollar", row) if row else ""
    return ""
