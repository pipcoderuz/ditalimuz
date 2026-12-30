"""/aloqa/ — «Biz bilan aloqa» sahifasi: foydalanuvchiga o'z suhbati, administratorga hamma suhbatlar bitta oynada.

Administrator sahifasining manzili (assets/src/support.js uni sahifani yangilamasdan almashtiradi):
  ?suhbat=<foydalanuvchi id>  &holat=kutmoqda|yopilgan|bloklangan  &kurs=<id>  &q=ism  &n=100 (qatorlar soni)
"""
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Max, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.models import PlatformSettings, User
from accounts.permissions import admin_required
from courses.models import Course, Enrollment
from courses.services import course_progress
from design.texts import tr

from . import chat, support
from .models import ChatMessage

PAGE = 50
# Tanlanadigan muddatlar (soat)
DURATIONS = {1: "1 soat", 3: "3 soat", 8: "8 soat", 24: "1 kun", 72: "3 kun", 168: "7 kun", 720: "30 kun"}


def _durations(*hours, current=None):
    return [(h, tr(DURATIONS[h]), h == current) for h in hours]


@login_required
def page(request):
    return _desk(request) if request.user.is_platform_admin else _own(request)


# ------------------------------------------------------------------ Foydalanuvchi
def _own(request):
    user = request.user
    room = support.room_for(user)
    denial = support.denial(user)
    return render(request, "community/support.html", {
        "room": room, "denial": denial, "closed": not denial and support.is_closed(room.support),
        "staff_online": any(a.is_online for a in support.admins()),
    })


# ------------------------------------------------------------------ Administrator
def _found_users(words, exclude):
    """Hali yozishilmagan odamga ham shu yerdan birinchi bo'lib yozsa bo'ladi."""
    people = User.objects.filter(is_active=True, approval_status=User.Approval.APPROVED).exclude(role=User.Role.ADMIN).exclude(pk__in=exclude)
    return people.filter(_name_q(words)).order_by("last_name", "username")[:15]


def _name_q(words, path=""):
    q = Q()
    for w in words:
        q &= Q(**{f"{path}username__icontains": w}) | Q(**{f"{path}first_name__icontains": w}) | Q(**{f"{path}last_name__icontains": w})
    return q


def _seen(user):
    """«bugun 14:05», «kecha 14:05» yoki sana; hech qachon kirmagan bo'lsa — bo'sh."""
    at = user.last_seen or user.last_login
    if not at:
        return ""
    at = timezone.localtime(at)
    day = {0: tr("bugun"), 1: tr("kecha")}.get((timezone.localdate() - at.date()).days) or at.strftime("%d.%m.%Y")
    return f"{day} {at:%H:%M}"


def _desk(request):
    get = request.GET
    status, q, course = get.get("holat", ""), get.get("q", "").strip(), get.get("kurs", "")
    course = int(course) if course.isdecimal() else None
    limit = min(int(get["n"]), 1000) if get.get("n", "").isdecimal() else PAGE
    opened = None
    if get.get("suhbat", "").isdecimal():
        opened = get_object_or_404(User.objects.exclude(role=User.Role.ADMIN), pk=int(get["suhbat"]))

    def url(**changes):
        params = {"suhbat": opened.pk if opened else None, "holat": status, "kurs": course, "q": q, **changes}
        return "?" + urlencode({k: v for k, v in params.items() if v})

    base = support.conversations()
    if course:
        base = base.filter(room__student__in=Enrollment.objects.current().filter(course=course).values("student"))
    blocked, closed = support.blocked_q(), support.closed_q()
    parts = {"": base.exclude(blocked).exclude(closed), "kutmoqda": base.exclude(blocked).filter(waiting=True),
             "yopilgan": base.exclude(blocked).filter(closed), "bloklangan": base.filter(blocked)}
    status = status if status in parts else ""
    # Ism qidirilganda holatidan qat'i nazar hammasi topiladi
    rows = base.filter(_name_q(q.split(), "room__student__")) if q else parts[status]
    chats = list(rows[:limit + 1])
    more, chats = len(chats) > limit, chats[:limit]

    people = [c.room.student for c in chats] + ([opened] if opened else [])
    courses = {}
    for e in Enrollment.objects.current().filter(student__in=people).select_related("course").order_by("course__title"):
        courses.setdefault(e.student_id, []).append(e)
    rooms = [c.room_id for c in chats]
    last_ids = ChatMessage.objects.filter(room__in=rooms).order_by().values("room").annotate(last=Max("id")).values("last")
    last = {m.room_id: m for m in ChatMessage.objects.filter(id__in=last_ids).prefetch_related("attachments")}
    unread = dict(ChatMessage.objects.filter(room__in=rooms, id__gt=F("room__support__staff_read_id"), sender=F("room__student"))
                  .order_by().values_list("room").annotate(n=Count("id")))
    items = []
    for c in chats:
        person, m = c.room.student, last.get(c.room_id)
        active = opened is not None and person.pk == opened.pk
        items.append({
            "person": person, "active": active, "url": url(suhbat=person.pk), "unread": 0 if active else unread.get(c.room_id, 0),
            "waiting": c.waiting, "blocked": c.is_blocked, "at": c.last_message_at, "courses": [e.course.title for e in courses.get(person.pk, [])],
            "preview": chat.preview(m)[:120] if m else "", "mine": bool(m) and m.sender_id != person.pk,
        })

    settings = PlatformSettings.get()
    ctx = {
        "rows": items, "more_url": url(n=limit + PAGE) if more else "", "q": q, "status": status, "course": course, "opened": opened,
        "chips": [{"label": label, "n": parts[key].count(), "url": url(holat=key, q="", suhbat=None), "active": not q and status == key}
                  for key, label in (("", tr("Ochiq")), ("kutmoqda", tr("Javob kutmoqda")), ("yopilgan", tr("Yopilgan")), ("bloklangan", tr("Bloklangan")))],
        "courses": Course.objects.order_by("title"), "list_url": url(suhbat=None),
        "found": [{"person": u, "url": url(suhbat=u.pk)} for u in _found_users(q.split(), base.values("room__student"))] if q else [],
        "is_open": support.is_open(), "off_at": settings.support_off_at if support.is_open() else None, "all_chats_on": settings.chat_enabled,
        "off_choices": _durations(1, 3, 8, 24, 168), "idle_choices": _durations(1, 8, 24, 72, 168, 720, current=settings.support_idle_hours),
        "back": request.get_full_path(),
    }
    if opened:
        room = support.room_for(opened)
        mine = courses.get(opened.pk, [])
        for e in mine:
            e.percent = course_progress(opened, e.course)[2]
        ctx.update(room=room, state=room.support, closed=support.is_closed(room.support), person=opened, person_courses=mine, person_seen=_seen(opened),
                   block_choices=_durations(1, 24, 168, 720))
    return render(request, "community/support_desk.html", ctx)


# ------------------------------------------------------------------ Administrator amallari
def _back(request, default):
    back = request.POST.get("next", "")
    ok = url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    return redirect(back if ok else default)


def _hours(request, name):
    value = request.POST.get(name, "")
    return int(value) if value.isdecimal() and int(value) in DURATIONS else 0


@admin_required
@require_POST
def action(request, user_id, name):
    person = get_object_or_404(User.objects.exclude(role=User.Role.ADMIN), pk=user_id)
    room, who = support.room_for(person), person.display_name
    if name == "yopish":
        support.close(room)
        messages.success(request, tr("{ism} bilan suhbat yopildi. Yangi xabar kelsa, qayta ochiladi.", ism=who))
        return _back(request, reverse("community:support"))
    if name == "bloklash":
        support.block(room, request.user, _hours(request, "muddat"), request.POST.get("sabab", "").strip())
        messages.success(request, tr("{ism} bu chatga yoza olmaydi.", ism=who))
    elif name == "ochish":
        support.unblock(room)
        messages.success(request, tr("{ism} yana yoza oladi.", ism=who))
    else:
        raise Http404
    return _back(request, support.desk_url(person.pk))


@admin_required
@require_POST
def settings_update(request):
    """Hamma uchun: chatni yoqish yoki o'chirish, o'zi o'chadigan vaqt va jim turgan suhbatning yopilishi."""
    s, was_open = PlatformSettings.get(), support.is_open()
    s.support_enabled = request.POST.get("yoqilgan") == "1"
    choice, hours = request.POST.get("ochadi", ""), _hours(request, "ochadi")
    if not s.support_enabled or choice != "avvalgi" or not was_open:
        s.support_off_at = timezone.now() + timedelta(hours=hours) if s.support_enabled and hours else None
    s.support_idle_hours = _hours(request, "jim")
    s.save()
    messages.success(request, tr("Saqlandi. Chat yoqilgan.") if s.support_enabled else tr("Saqlandi. Chat o'chirilgan: adminlardan boshqa hech kim yoza olmaydi."))
    return _back(request, reverse("community:support"))
