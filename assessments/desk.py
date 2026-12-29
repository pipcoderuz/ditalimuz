"""Baholash bo'limi (/baholash/): hamma kurslarning ishlari bitta navbatda, talabalar savollari esa alohida ro'yxatda.

Kutayotgan ishlar yuborilgan sanasi bo'yicha tepada turadi (eng ko'p kutgani birinchi), baholanganlari pastga tushadi.
Kurs tanlansa (/baholash/<kurs>/), chap menyuda uning mavzulari chiqadi. Hammasi manzilda turadi, sahifani assets/src/desk.js
yangilamasdan almashtiradi:

  ?b=mavzu-5        bo'lim: navbat, savollar; kurs ichida yana mavzu-<id>, modul-<id>, yakuniy
  &ish=assignment-7&talaba=3   ochilgan ish; ish=chat-<kurs_id> — talabaning kurs chati (kurs sahifasida ish=chat ham bo'ladi)
  &holat=kutmoqda|baholangan   &q=ism   &n=100 (ko'rsatiladigan qatorlar soni)

Test avtomatik baholanadi, shuning uchun umumiy navbatga kirmaydi — natijasi o'z mavzusida ko'rinadi. Bahoni kursni boshqaradigan
o'qituvchi yoki administrator qo'yadi, savollar chat javobgarlariga ko'rinadi. Kim qaysi talabani ko'rishi courses/access.py da hal bo'ladi.
"""
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from accounts.permissions import teacher_required
from accounts.richtext import excerpt
from community import chat
from community.models import ChatMessage, ChatRoom
from courses.access import only_visible, visible_enrollments
from courses.models import Course
from courses.tasks import best_attempts, can_answer, review_context, work_result, work_view
from design.texts import get_text

from .sessions import close_expired
from .models import OpenAnswer, Quiz, Submission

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


def _in_section(kind, rows, section):
    name, _, pk = section.partition("-")
    if name == "mavzu":
        return rows.filter(**{f"{kind}__topic": pk})
    if kind == "question":                    # ochiq savol faqat mavzuda bo'ladi
        return rows.none()
    return rows.filter(**{f"{kind}__topic": None, f"{kind}__module": pk if name == "modul" else None})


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


def _graded(works, attempts, limit):
    """Baholanganlar, oxirgi baholangani birinchi."""
    if limit <= 0:
        return []
    found = [(w.done, _row(kind, w)) for kind, rows in works
             for w in rows.filter(status="graded").annotate(done=Coalesce("graded_at", "submitted_at"))
             .select_related("student", f"{kind}__course").order_by("-done", "-pk")[:limit]]
    found += [(at.submitted_at or timezone.now(), _row("quiz", at)) for at in attempts]
    return [row for _, row in sorted(found, key=lambda x: x[0], reverse=True)[:limit]]


def _attempts(user, course, section, q):
    """Bo'limdagi testlarning eng yaxshi natijalari."""
    if not course.can_manage(user):
        return []
    name, _, pk = section.partition("-")
    quizzes = course.quizzes.exclude(kind=Quiz.Kind.PRETEST)
    quizzes = quizzes.filter(topic=pk) if name == "mavzu" else quizzes.filter(topic=None, module=pk if name == "modul" else None)
    items = quizzes.in_bulk()
    people = User.objects.filter(pk__in=visible_enrollments(user).filter(course=course).values("student")).in_bulk()
    out = []
    for (quiz_id, student_id), at in best_attempts(items, student__in=people).items():
        at.quiz, at.student = items[quiz_id], people[student_id]
        if all(word.lower() in f"{at.student.display_name} {at.student.username}".lower() for word in q.split()):
            out.append(at)
    return out


# ------------------------------------------------------------------ Savollar (chatlar)
def _rooms(user, courses):
    """Xabar yozilgan kurs va topshiriq chatlari hamda ulardagi o'qilmagan xabarlar: (xonalar, {xona_id: soni}).

    O'qilmaganlar faqat chat javobgariga hisoblanadi: nazorat qiladigan admin ro'yxatida boshqa o'qituvchi javob beradigan
    savollar yig'ilib qolmasin."""
    if not chat.chat_enabled():
        return ChatRoom.objects.none(), {}
    rooms = only_visible(chat.answered_rooms(user).filter(course__in=courses, kind__in=[ChatRoom.Kind.COURSE, ChatRoom.Kind.ITEM]), user, "course")
    own = only_visible(chat.participant_rooms(user).filter(course__in=courses).exclude(kind=ChatRoom.Kind.DIRECT), user, "course")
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
        rows.append({"key": room.item_key or f"chat-{room.course_id}", "student": room.student, "course": room.course, "at": message.created_at, "status": "none",
                     "icon": ICONS.get(kind, "💬"), "title": _title(kind, room.item) if kind else get_text("desk.kurs_chati"),
                     "text": chat.preview(message)[:120], "unread": unread.get(pk, 0)})
    return rows, len(order)


# ------------------------------------------------------------------ Chap menyu
def _count_by(works, field):
    """{qiymat: kutayotgan ishlar soni}; field — topshiriq yoki savolning maydoni."""
    out = {}
    for kind, rows in works:
        for value, n in rows.filter(status="submitted").order_by().values_list(f"{kind}__{field}").annotate(n=Count("pk")):
            out[value] = out.get(value, 0) + n
    return out


def _course_links(courses, works, unread):
    """Hamma kurslar sahifasida: kurslar ro'yxati. Ishi borlari tepada."""
    pending = _count_by(works, "course")
    asked = {}
    for pk, course_id in ChatRoom.objects.filter(pk__in=unread).values_list("pk", "course"):
        asked[course_id] = asked.get(course_id, 0) + unread[pk]
    links = [{"key": f"kurs-{c.pk}", "url": reverse("assessments:desk_course", args=[c.slug]), "title": c.title, "icon": "📚",
              "pending": pending.get(c.pk, 0), "unread": asked.get(c.pk, 0)} for c in courses]
    return sorted(links, key=lambda x: (not x["pending"], not x["unread"]))


def _course_sections(course, works):
    """Kurs sahifasida: baholanadigan narsasi bor modul va mavzular. (modullar, kurs yakuni)"""
    quizzes, assignments, questions = course.quizzes.exclude(kind=Quiz.Kind.PRETEST), list(course.assignments.all()), list(course.open_questions.all())

    def place(x):
        module = getattr(x, "module_id", None)
        return f"mavzu-{x.topic_id}" if x.topic_id else f"modul-{module}" if module else "yakuniy"

    used, waiting = {place(x) for x in [*quizzes, *assignments, *questions]}, {}
    counts = {kind: _count_by([(kind, rows)], "pk") for kind, rows in works}
    for kind, found in (("assignment", assignments), ("question", questions)):
        for x in found:
            waiting[place(x)] = waiting.get(place(x), 0) + counts[kind].get(x.pk, 0)

    def link(key, title, icon):
        return {"key": key, "url": f"?b={key}", "title": title, "icon": icon, "pending": waiting.get(key, 0), "unread": 0}

    modules = []
    for m in course.modules.prefetch_related("topics"):
        links = [link(f"mavzu-{t.pk}", t.title, "📄") for t in m.topics.all() if f"mavzu-{t.pk}" in used]
        if f"modul-{m.pk}" in used:
            links.append(link(f"modul-{m.pk}", get_text("desk.modul_ishlari"), "🧩"))
        if links:
            modules.append({"module": m, "links": links, "waiting": sum(x["pending"] for x in links)})
    return modules, link("yakuniy", get_text("course.kurs_yakuni"), "🏁") if "yakuniy" in used else None


# ------------------------------------------------------------------ Ochilgan ish
def _open_work(request, key, student_id, course=None):
    """Ochilgan ish yoki kurs chati. Chat ochilishi bilan o'qilgan hisoblanadi, shuning uchun ro'yxatdan oldin chaqiriladi."""
    if not key:
        return None
    if key == "chat" and course:
        key = f"chat-{course.pk}"
    kind, _, pk = key.partition("-")
    if not (student_id.isdecimal() and pk.isdecimal()):
        raise Http404
    if kind == "chat":
        owner = get_object_or_404(Course, pk=pk)
        student = get_object_or_404(User, pk=student_id, enrollments__course=owner)
        if not can_answer(request.user, owner, student):
            raise PermissionDenied
        ctx = {"kind": "chat", "student": student, "work_course": owner, "room": chat.course_room(owner, student)}
    else:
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
    close_expired(quiz__course__in=courses)
    user, params = request.user, request.GET
    opened = _open_work(request, params.get("ish", ""), params.get("talaba", ""), course)
    works = _works(user, course)
    rooms, unread = _rooms(user, courses)

    # ---------- chap menyu ----------
    answers = can_answer(user, course) if course else chat.chat_enabled()
    top = [{"key": "navbat", "url": "?b=navbat", "title": get_text("desk.navbat"), "icon": "📥", "pending": sum(_count_by(works, "course").values()), "unread": 0}]
    if answers:
        top.append({"key": "savollar", "url": "?b=savollar", "title": get_text("desk.savollar"), "icon": "💬", "pending": 0, "unread": sum(unread.values())})
    modules, final = _course_sections(course, works) if course else ([], None)
    links = top + [x for m in modules for x in m["links"]] + ([final] if final else [])
    current = params.get("b") or _home_section(opened)
    section = next((x for x in links if x["key"] == current), top[0])
    name = section["key"]

    # ---------- tanlangan bo'limdagi qatorlar ----------
    status, q = params.get("holat", "") if name != "savollar" else "", params.get("q", "").strip()
    if status not in STATES:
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
        shown = works if name == "navbat" else [(kind, _in_section(kind, found, name)) for kind, found in works]
        shown = [(kind, _by_name(found, q)) for kind, found in shown]
        attempts = _attempts(user, course, name, q) if name != "navbat" else []
        waiting = sum(found.filter(status="submitted").count() for _, found in shown)
        done = sum(found.filter(status="graded").count() for _, found in shown) + len(attempts)
        for value, label, n in (("", "desk.hammasi", waiting + done), ("kutmoqda", "desk.kutmoqda", waiting), ("baholangan", "desk.baholangan", done)):
            chips.append({"label": get_text(label), "n": n, "url": url(holat=value), "active": value == status})
        queue = _pending(shown, limit)
        upcoming = _next(queue, opened)
        pending = queue if status != "baholangan" else []
        graded = _graded(shown, attempts, limit - len(pending)) if status != "kutmoqda" else []
        groups = [{"title": get_text("desk.kutmoqda"), "rows": pending}, {"title": get_text("desk.baholangan"), "rows": graded}]
        rows, total = pending + graded, {"": waiting + done, "kutmoqda": waiting, "baholangan": done}[status]
        mine = {(r.item_key, r.student_id): unread[r.pk] for r in ChatRoom.objects.filter(pk__in=unread, kind=ChatRoom.Kind.ITEM)} if unread else {}
        for r in rows:
            r["unread"] = mine.get((r["key"], r["student"].pk), 0)
    for r in rows:
        r["active"], r["url"] = _is_open(r, opened), url(ish=r["key"], talaba=r["student"].pk)

    ctx = {
        "course": course, "top": top, "modules": modules, "final": final, "section": section, "groups": [g for g in groups if g["rows"]], "rows": rows,
        "course_links": [] if course else _course_links(courses, works, unread), "chips": chips, "q": q, "status": status, "list_url": url(),
        "next_url": url(ish=upcoming["key"], talaba=upcoming["student"].pk) if upcoming else _elsewhere(user, course, name, opened, works, rooms, unread),
        "more_url": url(n=limit + PAGE, ish=params.get("ish", ""), talaba=params.get("talaba", "")) if total > len(rows) else "",
        "opened": bool(opened), "many_courses": not course or _courses(user)[:2].count() > 1,
    }
    return render(request, "assessments/desk.html", {**(opened or {}), **ctx})


def _is_open(row, opened):
    return bool(opened) and (row["key"], row["student"].pk) == (opened["open_key"], opened["student"].pk)


def _home_section(opened):
    """Bo'lim berilmagan havola (bildirishnoma, chat) qaysi ro'yxatda ochiladi."""
    if not opened or opened["kind"] not in ("chat", "quiz"):
        return "navbat"
    if opened["kind"] == "chat":
        return "savollar"
    quiz = opened["item"]
    return f"mavzu-{quiz.topic_id}" if quiz.topic_id else f"modul-{quiz.module_id}" if quiz.module_id else "yakuniy"


def _elsewhere(user, course, section, opened, works, rooms, unread):
    """Bo'limda kutayotgan ish qolmadi: kursning umumiy navbati, keyin boshqa kurslar, keyin javobsiz savollar."""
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
