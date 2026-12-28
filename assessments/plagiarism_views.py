"""Plagiat sahifalari: ro'yxat, ikki ishni yonma-yon solishtirish, uch va undan ko'p ishni birga ko'rish, sozlash."""
from collections import Counter

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from accounts.permissions import teacher_required
from courses.access import can_grade
from courses.models import Course
from courses.services import grading_url
from design.texts import get_text

from . import plagiarism
from .models import PlagiarismFlag, WorkFingerprint
from .similarity import Print, find_blocks, pair_blocks, rows_of

STATUSES = PlagiarismFlag.Status.values
TABS = (("open", "check.korib_chiqilmagan"), ("confirmed", "check.tasdiqlangan"), ("dismissed", "check.asossiz"))


def _manage(request, course, students):
    """Solishtirishni talabalardan kamida bittasini baholaydigan o'qituvchi ko'radi."""
    if not any(can_grade(request.user, course, s) for s in students):
        raise PermissionDenied


def _flag(request, pk):
    flag = get_object_or_404(PlagiarismFlag.objects.select_related(*plagiarism.FLAG_RELATIONS), pk=pk)
    _manage(request, flag.item.course, [w.student_id for w in flag.works])
    return flag


@teacher_required
def plagiarism_list(request):
    flags = list(plagiarism.flags_for(request.user))
    status = request.GET.get("holat")
    status = status if status in STATUSES else PlagiarismFlag.Status.OPEN
    kind, _, pk = request.GET.get("ish", "").partition("-")        # bitta savol yoki topshiriq: ?ish=topshiriq-5
    if kind in plagiarism.KINDS and pk.isdigit():
        flags = [f for f in flags if (plagiarism.item_kind(f.item), f.item.pk) == (kind, int(pk))]
    by_status = {s: plagiarism.group_flags([f for f in flags if f.status == s]) for s in STATUSES}
    courses = _courses(request.user)
    return render(request, "assessments/plagiarism_list.html", {
        "groups": by_status[status], "status": status, "ish": request.GET.get("ish", ""),
        "tabs": [(s, get_text(key), len(by_status[s])) for s, key in TABS],
        "enabled": any(m.objects.filter(course__in=courses, check_plagiarism=True).exists() for m in plagiarism.KINDS.values()),
    })


@teacher_required
def plagiarism_open(request, pk):
    """Bildirishnomadagi havola: juftlik yoki guruh sahifasiga olib boradi."""
    return redirect(plagiarism.group_of(_flag(request, pk), request.user).url)


@teacher_required
@require_POST
def plagiarism_update(request, pk):
    """Bitta juftlik yoki (hammasi=1) butun guruh bo'yicha qaror."""
    flag = _flag(request, pk)
    status = request.POST.get("status")
    if status in STATUSES:
        flags = plagiarism.group_of(flag, request.user).flags if request.POST.get("hammasi") else [flag]
        PlagiarismFlag.objects.filter(pk__in=[f.pk for f in flags]).update(status=status)
        messages.success(request, get_text(f"check.saved_{status}"))
    return redirect("assessments:plagiarism_list")


# ------------------------------------------------------------------ Belgilangan matn
def _segments(part, spans):
    """Matnni bo'laklarga ajratadi. spans: [(boshi, oxiri, atributlar, o'zgargan tokenlar)], tartiblangan."""
    out, at = [], 0
    for start, end, attrs, changed in spans:
        begin, stop = part.tokens[start].start, part.tokens[end - 1].end
        out.append(escape(part.text[at:begin]))
        out.append(f"<mark {attrs}>")
        at = begin
        for t in changed:
            token = part.tokens[t]
            out += [escape(part.text[at:token.start]), "<u>", escape(part.text[token.start:token.end]), "</u>"]
            at = token.end
        out += [escape(part.text[at:stop]), "</mark>"]
        at = stop
    out.append(escape(part.text[at:]))
    return mark_safe("".join(out))


def _side(work, side, parts, blocks, other_parts, other_blocks, percent):
    where = {(b.part, t): n for n, b in enumerate(other_blocks) for t in range(b.start, b.end)}
    spans, changes = {}, 0
    for n, b in enumerate(blocks):
        part, other = parts[b.part], other_parts[b.target_part]
        changed = []
        for t in range(b.start, b.end):
            if part.kind == "code" and part.raw(t) != other.raw(b.target + t - b.start):
                changed.append(t)
        changes += len(changed)
        to = where.get((b.target_part, b.target), 0)
        attrs = f'id="{side}-{n}" class="same same-{b.color}" data-to="{"b" if side == "a" else "a"}-{to}" tabindex="0"'
        spans.setdefault(b.part, []).append((b.start, b.end, attrs, changed))
    return {
        "work": work, "student": work.student, "sent": plagiarism.sent_at(work), "percent": percent, "changes": changes, "side": side,
        "parts": [{"name": p.name, "code": p.kind == "code", "same": n in spans, "html": _segments(p, spans.get(n, []))}
                  for n, p in enumerate(parts)],
    }


def _open_url(user, work):
    """Baholash bo'limidagi shu ish. Boshqa o'qituvchining talabasi bo'lsa, havola yo'q."""
    item = plagiarism.item_of(work)
    if not can_grade(user, item.course, work.student_id):
        return ""
    return grading_url(item.course, f"{'assignment' if plagiarism.item_kind(item) == 'topshiriq' else 'question'}-{item.pk}", work.student_id)


@teacher_required
def plagiarism_pair(request, kind, pk, student_a, student_b):
    """Ikki talabaning ishi yonma-yon. Oldin yuborgani chapda."""
    if kind not in plagiarism.KINDS or student_a == student_b:
        raise Http404
    item = get_object_or_404(plagiarism.KINDS[kind].objects.select_related("course", "topic"), pk=pk)
    _manage(request, item.course, pair)
    pair = {student_a, student_b}
    flags = [f for f in item.plagiarism_flags.select_related(*plagiarism.FLAG_RELATIONS) if {w.student_id for w in f.works} == pair]
    flag = flags[0] if flags else None
    works = list(flag.works) if flag else [w for w in plagiarism.latest_works(item) if w.student_id in pair]
    if len(works) != 2:
        raise Http404
    works.sort(key=plagiarism.sent_at)
    skip = plagiarism.skip_grams(item)
    parts = [plagiarism.work_parts(w) for w in works]
    blocks = pair_blocks(*parts, skip)
    prints = [Print(rows_of(p), skip) for p in parts]
    sides = [_side(works[n], "ab"[n], parts[n], blocks[n], parts[1 - n], blocks[1 - n], prints[n].share_in(prints[1 - n])) for n in (0, 1)]
    for side in sides:
        side["url"] = _open_url(request.user, side["work"])
    group = plagiarism.group_of(flag, request.user) if flag else None
    return render(request, "assessments/plagiarism_pair.html", {
        "item": item, "title": plagiarism.item_title(item), "course": item.course, "sides": sides, "flag": flag, "details": flag.details if flag else {},
        "changes": sides[0]["changes"], "marked": bool(blocks[0]),
        "group": group if group and len(group.works) > 2 else None,
    })


@teacher_required
def plagiarism_group(request, pk):
    """Uch va undan ko'p o'xshash ish: bitta ish asos qilib olinadi, har bir joyi nechta talabada takrorlangani ko'rsatiladi."""
    flag = _flag(request, pk)
    group = plagiarism.group_of(flag, request.user)
    if len(group.works) == 2:
        return redirect(group.url)
    works = sorted(group.works.values(), key=plagiarism.sent_at)
    choices = [w for w in works if can_grade(request.user, flag.item.course, w.student_id)]      # guruhlar bo'lingan bo'lsa, boshqa o'qituvchining talabasi asos bo'lmaydi
    base = next((w for w in choices if str(w.student_id) == request.GET.get("asos")), choices[0])
    skip = plagiarism.skip_grams(flag.item)
    parts = {w: plagiarism.work_parts(w) for w in works}
    base_parts = parts[base]
    base_print = Print(rows_of(base_parts), skip)
    who, others = {}, []                             # who: {(qism, token): [talaba_id]}
    for w in works:
        if w is base:
            continue
        for b in find_blocks(base_parts, parts[w], skip):
            for t in range(b.start, b.end):
                who.setdefault((b.part, t), []).append(w.student_id)
        others.append({"student": w.student, "sent": plagiarism.sent_at(w), "url": plagiarism.pair_url(base, w),
                       "percent": base_print.share_in(Print(rows_of(parts[w]), skip))})
    others.sort(key=lambda o: -o["percent"])
    shown = []
    for n, p in enumerate(base_parts):
        spans, t = [], 0
        while t < len(p.tokens):
            ids, start = who.get((n, t)), t
            while t < len(p.tokens) and who.get((n, t)) == ids:
                t += 1
            if ids:
                heat = max(1, round(3 * len(ids) / len(others)))
                attrs = f'class="same heat-{heat}" data-who="{" ".join(map(str, ids))}" tabindex="0"'
                spans.append((start, t, attrs, []))
        shown.append({"name": p.name, "code": p.kind == "code", "same": bool(spans), "html": _segments(p, spans)})
    return render(request, "assessments/plagiarism_group.html", {
        "item": flag.item, "title": group.title, "course": flag.item.course, "flag": flag, "group": group, "works": works, "choices": choices, "base": base,
        "base_sent": plagiarism.sent_at(base), "base_url": _open_url(request.user, base), "others": others, "parts": shown,
    })


# ------------------------------------------------------------------ Sozlash
def _courses(user):
    return Course.objects.managed_by(user)


def _course_items(course):
    """Kursdagi savol va topshiriqlar bo'limlari bilan: [(sarlavha, [element])]"""
    sections = []
    for module in course.modules.prefetch_related("topics__open_questions", "topics__assignments", "assignments"):
        for topic in module.topics.all():
            sections.append((f"{module.title} · {topic.title}", [*topic.assignments.all(), *topic.open_questions.all()]))
        sections.append((module.title, list(module.assignments.all())))
    sections.append(("", list(course.assignments.filter(module=None, topic=None))))
    return [(title, items) for title, items in sections if items]


@teacher_required
def plagiarism_settings(request):
    """Qaysi savol va topshiriqlarda tekshirilishini tanlash. Yoqilganda yuborib bo'lingan ishlar ham solishtiriladi."""
    courses = list(_courses(request.user).order_by("title"))
    slug = request.POST.get("kurs") or request.GET.get("kurs")
    course = next((c for c in courses if c.slug == slug), courses[0] if courses else None)
    sections = _course_items(course) if course else []
    rows = [(f"{plagiarism.item_kind(i)}-{i.pk}", i) for _, items in sections for i in items]
    if request.method == "POST" and course:
        chosen, found = set(request.POST.getlist("ish")), 0
        for key, item in rows:
            if (key in chosen) != item.check_plagiarism:
                item.check_plagiarism = key in chosen
                item.save(update_fields=["check_plagiarism"])
                if item.check_plagiarism:
                    found += plagiarism.scan(item)
        messages.success(request, get_text("check.settings_saved"))
        if found:
            messages.warning(request, get_text("check.scan_found", soni=found, n=found))
        return redirect(f"{reverse('assessments:plagiarism_settings')}?kurs={course.slug}")
    unread = Counter()
    for a, q in WorkFingerprint.objects.filter(comparable=False).values_list("submission__assignment", "answer__question"):
        unread[f"topshiriq-{a}" if a else f"savol-{q}"] += 1
    keys = dict((id(i), k) for k, i in rows)
    return render(request, "assessments/plagiarism_settings.html", {
        "courses": courses, "course": course,
        "sections": [(title, [{"key": keys[id(i)], "item": i, "title": plagiarism.item_title(i), "question": keys[id(i)].startswith("savol"),
                               "unread": unread[keys[id(i)]] if i.check_plagiarism else 0} for i in items]) for title, items in sections],
    })
