"""Hammaga, saytga kirmagan mehmonga ham ochiq sahifalar: kurslar katalogi, kurs sahifasi, sinov darsi, havola rasmi, sitemap.

Mehmon faqat NASHR QILINGAN, «faqat taklif bilan» bo'lmagan kursning tavsifi, dasturi, o'qituvchisi va bitta sinov darsini (access.trial_open) ko'radi. Test, topshiriq,
chat, talabalar va boshqa mavzular matni bu yerga chiqmaydi.
"""
import hashlib

from django.contrib.auth.views import redirect_to_login
from django.contrib.sitemaps import Sitemap
from django.contrib.sitemaps.views import sitemap
from django.core.cache import cache
from django.db.models import Count, Prefetch, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import Truncator

from accounts.richtext import html_to_plain
from design.course_form import active_fields, as_text, catalog_fields, display_items, is_file
from design.dynamic import PREFIX
from design.models import FormFieldDef, SiteTheme
from design.texts import tr, word

from . import share_image
from .models import Course, Enrollment, Topic


# ------------------------------------------------------------------ Katalog
def _values(course, fd):
    """Kursning filtr maydonidagi tanlovi: doim ro'yxat."""
    value = (course.extra_data or {}).get(fd.key)
    if value in (None, "", []) or is_file(value) or isinstance(value, bool):
        return []
    return [as_text(v) for v in value] if isinstance(value, list) else [as_text(value)]


def _filters(params, courses, fields):
    """Filtr maydonlari va ulardan o'tgan kurslar. Hech qaysi kursda tanlanmagan variant ko'rsatilmaydi."""
    filters = []
    for fd in fields:
        used = {v for c in courses for v in _values(c, fd)}
        chosen = params.get(PREFIX + fd.key, "")
        options = [v for v in fd.choices if v in used] + sorted(used - set(fd.choices))
        if options:
            filters.append({"fd": fd, "name": PREFIX + fd.key, "label": word(fd.label), "chosen": chosen if chosen in used else "",
                            "options": [{"value": v, "label": tr(v), "selected": v == chosen} for v in options]})
    for f in filters:
        if f["chosen"]:
            courses = [c for c in courses if f["chosen"] in _values(c, f["fd"])]
    return filters, courses


def course_tags(course, fields=None):
    """Kartadagi va havola rasmidagi belgilar: yo'nalish, daraja…"""
    return [tr(v) for fd in (catalog_fields() if fields is None else fields) for v in _values(course, fd)]


def course_list(request):
    user, q = request.user, request.GET.get("q", "").strip()
    courses = Course.objects.select_related("teacher", "trial_topic").annotate(
        student_count=Count("enrollments", filter=Q(enrollments__access="open"), distinct=True))
    courses = courses.filter(pk__in=Course.objects.visible_to(user).values("pk"))
    if q:
        courses = courses.filter(Q(title__icontains=q) | Q(description__icontains=q) | Q(title_ru__icontains=q) | Q(description_ru__icontains=q))
    fields = catalog_fields()
    filters, courses = _filters(request.GET, list(courses), fields)
    for c in courses:
        c.tags = course_tags(c, fields)
    mine = set(Enrollment.objects.current().filter(student=user).values_list("course_id", flat=True)) if user.is_authenticated and user.is_student else set()
    return render(request, "courses/course_list.html", {
        "courses": courses, "q": q, "filters": filters, "filtered": bool(q or any(f["chosen"] for f in filters)), "enrolled_ids": mine,
        "today": timezone.localdate()})


# ------------------------------------------------------------------ Mehmon uchun kurs sahifasi va sinov darsi
def _programme(course):
    """Modullar va mavzular nomi, ichidagi ishlar soni. Test va topshiriqlarning o'zi ko'rsatilmaydi."""
    counts = {}
    for kind, items in (("quiz", course.quizzes), ("assignment", course.assignments), ("question", course.open_questions)):
        for topic_id, n in items.live().filter(topic__isnull=False).order_by().values_list("topic").annotate(Count("id")):
            counts.setdefault(topic_id, {})[kind] = n
    return [{"module": m, "topics": [{"topic": t, "counts": counts.get(t.pk, {})} for t in m.topics.all()]} for m in course.modules.prefetch_related(Prefetch("topics", Topic.objects.live()), "topics__files")]


def closed_course(request):
    """«Faqat taklif bilan» kursga begona foydalanuvchi kirsa. Kurs nomi ham aytilmaydi, shuning uchun sahifa yo'li yo'q."""
    return render(request, "courses/closed_course.html", status=403)


def public_course(request, course):
    if not course.is_public:
        return redirect_to_login(request.get_full_path())       # o'qituvchi kirib, qoralamasini ocha olsin
    programme = _programme(course)
    return render(request, "courses/course_public.html", {
        "course": course, "programme": programme, "today": timezone.localdate(), "trial": course.open_trial,
        "topic_count": sum(len(m["topics"]) for m in programme), "work_count": course.quizzes.live().count() + course.assignments.live().count() + course.open_questions.live().count(),
        # biriktirilgan fayllar faqat kirganlarga: mehmonga nomi ham chiqmaydi
        "extra_items": [item for item in display_items(course) if item["kind"] != "file"], "share": share_tags(request, course),
    })


def trial_lesson(request, topic, state=None, reason=""):
    """Sinov darsi: faqat dars materiali. state — kirgan talabada (kursga yozilmagan yoki mavzu unga hali yopiq)."""
    course = topic.module.course
    return render(request, "courses/trial_lesson.html", {
        "course": course, "topic": topic, "files": topic.shown_files, "state": state, "reason": reason, "today": timezone.localdate(),
        "share": share_tags(request, course, title=f"{topic.title} — {course.title}", url=topic.get_absolute_url()),
    })


# ------------------------------------------------------------------ Havola rasmi va qidiruv tizimlari
def _picture(course):
    """Rasmga chiqadigan hamma narsa; shundan rasm manzilidagi versiya ham olinadi."""
    theme, data = SiteTheme.get(), course.extra_data or {}
    cover = next((data[fd.key]["file"] for fd in active_fields()
                  if fd.field_type == FormFieldDef.Type.IMAGE and fd.show_on_page and is_file(data.get(fd.key))), "")
    return {"title": course.title, "site_name": theme.site_name, "palette": theme.palette(), "tags": course_tags(course),
            "teacher": course.teacher.display_name if course.teacher else "", "cover": cover}


def _version(picture):
    return hashlib.sha256(repr(sorted(picture.items())).encode()).hexdigest()[:12]


def share_tags(request, course, title="", url=""):
    """Messenjer va qidiruv tizimlari uchun sahifa ma'lumoti (courses/_share_head.html)."""
    if not course.is_public:
        return None
    image = reverse("courses:share_picture", args=[course.slug])
    return {"title": title or course.title, "description": Truncator(" ".join(html_to_plain(course.description).split())).chars(200),
            "url": request.build_absolute_uri(url or course.get_absolute_url()),
            "image": request.build_absolute_uri(f"{image}?v={_version(_picture(course))}")}


def share_picture(request, slug):
    picture = _picture(get_object_or_404(Course.objects.public().select_related("teacher"), slug=slug))
    body = cache.get_or_set(f"share-picture-{_version(picture)}", lambda: share_image.draw(**picture), 24 * 3600)
    return HttpResponse(body, content_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


class PageSitemap(Sitemap):
    def items(self):
        return ["home", "courses:course_list"]

    def location(self, name):
        return reverse(name)


class CourseSitemap(Sitemap):
    def items(self):
        return Course.objects.public().order_by("pk")


class TrialSitemap(Sitemap):
    def items(self):
        courses = Course.objects.public().filter(trial_topic__isnull=False).order_by("pk").select_related("trial_topic")
        return [c.trial_topic for c in courses if c.open_trial]


def site_map(request):
    return sitemap(request, {"sahifalar": PageSitemap, "kurslar": CourseSitemap, "sinov": TrialSitemap})


def robots(request):
    lines = ["User-agent: *", "Disallow: /admin/", "Disallow: /boshqaruv/", "", f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}", ""]
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")
