"""Baholash bo'limi (/baholash/): kursning tekshiriladigan ishlari va talabalar yozishmalari bitta sahifada.

Chapda bo'limlar: tekshirish navbati, kurs savollari, modullar va mavzular. O'rtada tanlangan bo'limdagi ishlar, o'ngda ochilgan ish:
javob, baho (courses/tasks.py) va chat. Hammasi manzilda turadi, sahifani assets/src/desk.js yangilamasdan almashtiradi:

  ?b=mavzu-5        bo'lim: navbat, savollar, mavzu-<id>, modul-<id>, yakuniy (berilmasa — ochilgan ishning bo'limi yoki navbat)
  &ish=assignment-7&talaba=3   ochilgan ish; ish=chat — talabaning kurs chati
  &holat=kutmoqda|baholangan   &q=ism   &n=100 (ko'rsatiladigan qatorlar soni)

Bahoni kursni boshqaradigan o'qituvchi yoki administrator qo'yadi, chatlar javobgarlarga ko'rinadi. Talabalar ro'yxati faqat
courses.access.visible_enrollments orqali olinadi.
"""
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Exists, Max, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.models import User
from accounts.permissions import teacher_required
from accounts.richtext import excerpt
from community import chat
from community.models import ChatRoom
from courses.access import visible_enrollments
from courses.models import Course
from courses.tasks import LABEL_KEYS, best_attempts, can_answer, review_context, review_room, work_result
from design.texts import get_text

from .models import OpenAnswer, Quiz, Submission

PAGE = 50
ICONS = {"quiz": "📝", "assignment": "💻", "question": "❓"}
FILTERS = {"kutmoqda": ("pending",), "baholangan": ("passed", "failed")}


# ------------------------------------------------------------------ Kurslar
def _courses(user):
    if user.is_platform_admin:
        return Course.objects.all()
    mine = Q(teacher=user)
    if chat.chat_enabled():
        mine |= Q(pk__in=chat.responder_course_ids(user))
    return Course.objects.filter(mine)


@teacher_required
def desk(request):
    user = request.user
    courses = list(_courses(user).select_related("teacher").order_by("title"))
    if len(courses) == 1:
        return redirect("assessments:desk_course", slug=courses[0].slug)

    def pending(model, course_field):
        """{kurs_id: tekshirilmagan ishlar soni} — faqat shu foydalanuvchiga ko'rinadigan talabalarniki."""
        seen = visible_enrollments(user).filter(course=OuterRef(course_field), student=OuterRef("student"))
        rows = model.objects.filter(Exists(seen), status=model.Status.SUBMITTED).order_by().values(course_field).annotate(n=Count("pk"))
        return {r[course_field]: r["n"] for r in rows}

    works, answers = pending(Submission, "assignment__course"), pending(OpenAnswer, "question__course")
    seen = visible_enrollments(user).filter(course=OuterRef("course"), student=OuterRef("student"))
    rooms = {}
    if chat.chat_enabled():
        rooms = dict(chat.participant_rooms(user).filter(Exists(seen), kind__in=[ChatRoom.Kind.COURSE, ChatRoom.Kind.ITEM])
                     .values_list("pk", "course"))
    unread = {}
    for room_id, n in chat.unread_by_room(user, rooms).items():
        unread[rooms[room_id]] = unread.get(rooms[room_id], 0) + n
    rows = [{"course": c, "pending": works.get(c.pk, 0) + answers.get(c.pk, 0) if c.can_manage(user) else 0,
             "unread": unread.get(c.pk, 0)} for c in courses]
    rows.sort(key=lambda r: (not r["pending"], not r["unread"]))
    return render(request, "assessments/desk_courses.html", {"rows": rows})


# ------------------------------------------------------------------ Bitta kurs
def _items(course):
    """Kurs elementlari dars tartibida: [{"kind", "obj", "key", "section", ...}]. Kirish testi baholanmaydi, u ro'yxatga kirmaydi."""
    found = [("quiz", q) for q in course.quizzes.exclude(kind=Quiz.Kind.PRETEST)]
    found += [("assignment", a) for a in course.assignments.all()] + [("question", q) for q in course.open_questions.all()]
    out = []
    for kind, obj in found:
        module_id = getattr(obj, "module_id", None)
        section = f"mavzu-{obj.topic_id}" if obj.topic_id else f"modul-{module_id}" if module_id else "yakuniy"
        out.append({"kind": kind, "obj": obj, "key": f"{kind}-{obj.pk}", "section": section, "icon": ICONS[kind],
                    "label": get_text(LABEL_KEYS[kind]), "title": excerpt(obj.text, 14) if kind == "question" else obj.title})
    return out


def _works(items, manage):
    """{(kalit, talaba_id): ish} — testda eng yaxshi urinish, topshiriqda oxirgi yuborilgani."""
    if not manage:
        return {}
    ids = {kind: [i["obj"].pk for i in items if i["kind"] == kind] for kind in LABEL_KEYS}
    out = {(f"quiz-{q}", s): at for (q, s), at in best_attempts(ids["quiz"]).items()}
    fields = ("student", "status", "passed", "submitted_at")
    for sb in Submission.objects.filter(assignment__in=ids["assignment"]).only(*fields, "assignment", "total_score", "is_late").order_by("submitted_at", "id"):
        out[f"assignment-{sb.assignment_id}", sb.student_id] = sb
    for oa in OpenAnswer.objects.filter(question__in=ids["question"]).only(*fields, "question", "score"):
        out[f"question-{oa.question_id}", oa.student_id] = oa
    return out


def _board(course, user, items):
    """(ishlar qatori, kurs chatlari qatori). O'qilmagan xabarlar faqat chat javobgariga hisoblanadi: nazorat qiladigan admin navbatida
    boshqa o'qituvchi javob bergan yozishmalar yig'ilib qolmasin."""
    students = User.objects.filter(enrollments__in=visible_enrollments(user).filter(course=course)).in_bulk()
    works = _works(items, course.can_manage(user))
    rooms, last, unread = {}, {}, {}
    if can_answer(user, course):
        for r in ChatRoom.objects.filter(course=course, kind__in=[ChatRoom.Kind.COURSE, ChatRoom.Kind.ITEM], messages__isnull=False).annotate(last=Max("messages__id")):
            rooms[r.item_key or "chat", r.student_id], last[r.pk] = r.pk, r.last
        if chat.is_responder(user, course):
            unread = chat.unread_by_room(user, rooms.values())

    by_key, order = {i["key"]: i for i in items}, {i["key"]: n for n, i in enumerate(items)}
    rows, talks = [], []
    for key, sid in works.keys() | rooms.keys():
        if sid not in students or (key != "chat" and key not in by_key):
            continue
        row = {"key": key, "student": students[sid], "unread": unread.get(rooms.get((key, sid)), 0), "late": False, "at": None}
        if key == "chat":
            talks.append({**row, "last": last[rooms[key, sid]], "status": "none"})
            continue
        item, work = by_key[key], works.get((key, sid))
        row.update(work_result(item["kind"], work, item["obj"]), item=item)
        if work is None:
            row["label"] = get_text("course_msg.faqat_xabar_yozgan")
        else:
            row.update(at=work.submitted_at, late=getattr(work, "is_late", False))
        rows.append(row)
    rows.sort(key=lambda r: (order[r["key"]], r["status"] != "pending", not r["unread"], r["student"].display_name.lower()))
    talks.sort(key=lambda r: (not r["unread"], -r["last"]))
    return rows, talks


def _queue(rows):
    """E'tibor kutayotganlar: tekshirilmagan ishlar (eng ko'p kutgani birinchi), keyin javobsiz xabarlar."""
    waiting = [r for r in rows if r["status"] == "pending" or r["unread"]]
    return sorted(waiting, key=lambda r: (r["status"] != "pending", r["at"].timestamp() if r["at"] else 0))


def _sections(course, items, rows, talks, answers):
    """Chap menyu. Elementi yo'q mavzu va modullar chiqmaydi: bu yerda faqat baholanadigan narsalar turadi."""
    used = {i["section"] for i in items}

    def link(key, title, icon, found):
        return {"key": key, "title": title, "icon": icon, "pending": sum(r["status"] == "pending" for r in found), "unread": sum(r["unread"] for r in found)}

    def part(key, title, icon):
        return link(key, title, icon, [r for r in rows if r["item"]["section"] == key])

    top = [link("navbat", get_text("desk.navbat"), "📥", rows)]
    if answers:
        top.append(link("savollar", get_text("desk.savollar"), "💬", talks))
    modules = []
    for m in course.modules.prefetch_related("topics"):
        links = [part(f"mavzu-{t.pk}", t.title, "📄") for t in m.topics.all() if f"mavzu-{t.pk}" in used]
        if f"modul-{m.pk}" in used:
            links.append(part(f"modul-{m.pk}", get_text("desk.modul_ishlari"), "🧩"))
        if links:
            modules.append({"module": m, "links": links, "waiting": sum(x["pending"] + x["unread"] for x in links)})
    return top, modules, part("yakuniy", get_text("course.kurs_yakuni"), "🏁") if "yakuniy" in used else None


def _open_work(request, course, key, student_id):
    """Ochilgan ish yoki kurs chati. Chat ochilishi bilan o'qilgan hisoblanadi, shuning uchun ro'yxatdan oldin chaqiriladi."""
    if not key:
        return None
    if not student_id.isdecimal():
        raise Http404
    if key == "chat":
        if not can_answer(request.user, course):
            raise PermissionDenied
        student = get_object_or_404(User, pk=student_id, enrollments__in=visible_enrollments(request.user).filter(course=course))
        ctx = {"kind": "chat", "student": student, "room": chat.course_room(course, student)}
    else:
        kind, _, pk = key.partition("-")
        if not pk.isdecimal():
            raise Http404
        ctx = review_context(request, kind, pk, student_id)
        if ctx["item"].course_id != course.pk:
            raise Http404
        ctx["room"] = review_room(ctx)
    if ctx["room"]:
        chat.mark_read(request.user, ctx["room"])
    return ctx


@teacher_required
def desk_course(request, slug):
    course, user = get_object_or_404(Course.objects.select_related("teacher"), slug=slug), request.user
    answers = can_answer(user, course)
    if not (course.can_manage(user) or answers):
        raise PermissionDenied
    key, student_id = request.GET.get("ish", ""), request.GET.get("talaba", "")
    opened = _open_work(request, course, key, student_id)

    items = _items(course)
    rows, talks = _board(course, user, items)
    top, modules, final = _sections(course, items, rows, talks, answers)
    links = top + [x for m in modules for x in m["links"]] + ([final] if final else [])
    current = request.GET.get("b") or ("savollar" if key == "chat" else next((i["section"] for i in items if i["key"] == key), "navbat"))
    section = next((x for x in links if x["key"] == current), top[0])

    # ---------- tanlangan bo'limdagi qatorlar ----------
    name = section["key"]
    found = _queue(rows) if name == "navbat" else talks if name == "savollar" else [r for r in rows if r["item"]["section"] == name]
    by_item = name not in ("navbat", "savollar")
    status, q = request.GET.get("holat", "") if by_item else "", request.GET.get("q", "").strip()
    if status not in FILTERS:
        status = ""
    if q:
        found = [r for r in found if q.lower() in r["student"].display_name.lower()]

    def url(**extra):
        params = {"b": name, "holat": status, "q": q, **extra}
        return "?" + urlencode({k: v for k, v in params.items() if v})

    chips = []
    if by_item:
        for value, label in (("", "desk.hammasi"), ("kutmoqda", "desk.kutmoqda"), ("baholangan", "desk.baholangan")):
            n = sum(not value or r["status"] in FILTERS[value] for r in found)
            chips.append({"label": get_text(label), "n": n, "url": url(holat=value), "active": value == status})
        if status:
            found = [r for r in found if r["status"] in FILTERS[status]]
    for r in found:
        r["active"] = r["key"] == key and str(r["student"].pk) == student_id
        r["url"] = url(ish=r["key"], talaba=r["student"].pk)
    limit = int(n) if (n := request.GET.get("n", "")).isdecimal() else PAGE
    upcoming = next((r["url"] for r in found if not r["active"] and (r["status"] == "pending" or r["unread"])), "")
    if not upcoming and key and name != "navbat":            # bo'lim tugadi — umumiy navbatdagi keyingisi
        row = next((r for r in _queue(rows) if not r.get("active")), None)
        upcoming = "?" + urlencode({"b": "navbat", "ish": row["key"], "talaba": row["student"].pk}) if row else ""

    ctx = {
        "course": course, "top": top, "modules": modules, "final": final, "section": section, "rows": found[:limit], "by_item": by_item,
        "chips": chips, "q": q, "status": status, "list_url": url(), "next_url": upcoming, "opened": bool(opened),
        "more_url": url(n=limit + PAGE, ish=key, talaba=student_id) if len(found) > limit else "",
        "many_courses": _courses(user)[:2].count() > 1,
    }
    return render(request, "assessments/desk.html", {**(opened or {}), **ctx})
