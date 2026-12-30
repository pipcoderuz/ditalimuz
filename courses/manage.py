"""Kursni boshqarish: yaratish, tahrirlash, tuzilish (modul va mavzular tartibi), nashr, nusxa va xavfsiz o'chirish."""
import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode, url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from accounts.permissions import teacher_required
from accounts.richtext import excerpt
from assessments.models import Assignment, Attempt, OpenAnswer, OpenQuestion, Quiz, Submission
from community.models import ChatMessage
from design.bilingual import both, original
from design.texts import get_text, tr
from gamification.forms import StartForm
from gamification.services import start_course

from . import preview, publishing, readiness, trash
from .course_form import CourseForm
from .duplicate import duplicate_course
from .models import Certificate, Course, Module, Topic, TopicProgress, TrashItem

RESERVED_SLUGS = {"yangi", "talabalarim", "taklif"}   # /kurslar/<slug>/ bilan to'qnashadigan sahifalar


# ------------------------------------------------------------------ Umumiy yordamchilar
def get_managed(request, course):
    if not course.can_manage(request.user):
        raise PermissionDenied
    return course


def _course(request, slug):
    return get_managed(request, get_object_or_404(Course.objects.select_related("teacher"), slug=slug))


def back(request, default):
    """?next= dagi (faqat shu saytdagi) sahifaga, bo'lmasa odatdagi joyga qaytadi."""
    nxt = request.GET.get("next") or request.POST.get("next") or ""
    if url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(nxt)
    return redirect(default)


def unique_slug(title):
    base = slugify(title)[:44].strip("-_") or "kurs"      # ustun 50 belgi; takrorlansa oxiriga raqam sig'ishi kerak
    slug, n = base, 2
    while slug in RESERVED_SLUGS or Course.objects.filter(slug=slug).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


def auto_order(qs, obj):
    if not obj.order:
        obj.order = (qs.aggregate(m=Max("order"))["m"] or 0) + 1


def opening_text(topic):
    """Yangi qo'shilgan, hali ochilmagan mavzu haqida o'qituvchiga."""
    if topic.is_draft:
        return get_text("draft.saqlandi", mavzu=topic.title)
    return get_text("draft.vaqtida", mavzu=topic.title, vaqt=f"{timezone.localtime(topic.publish_at):%d.%m.%Y %H:%M}")


# ------------------------------------------------------------------ Kurs
@teacher_required
def course_create(request):
    form = CourseForm(request.POST or None, request.FILES or None, user=request.user)
    start_form = StartForm(request.POST or None)
    if request.method == "POST" and form.is_valid() and start_form.is_valid():
        course = form.save(commit=False)
        course.teacher = course.teacher or request.user
        course.slug = unique_slug(original(course, "title"))
        course.is_published = False           # yangi kurs hali bo'sh: tayyor bo'lgach «Nashr qilish» bosiladi
        course.save()
        start_course(course, start_form.cleaned_data["achievements"])
        messages.success(request, get_text("course_msg.kurs_yaratildi_endi_modul_va"))
        return redirect("courses:structure", slug=course.slug)
    return render(request, "courses/course_form.html", {"form": form, "course": None, "start_form": start_form})


@teacher_required
def course_edit(request, slug):
    course = _course(request, slug)
    title, was_open = course.title, course.is_published                      # xato bo'lsa sarlavhada saqlanmagan nom ko'rinmasin
    form = CourseForm(request.POST or None, request.FILES or None, instance=course, user=request.user)
    if request.method == "POST" and form.is_valid():
        course = form.save(commit=False)
        unready = course.is_published and not was_open and bool(readiness.gaps(course))
        course.is_published = course.is_published and not unready
        course.save()
        messages.success(request, get_text("course_msg.kurs_malumotlari_saqlandi"))
        if not course.can_manage(request.user):
            return redirect("courses:course_list")
        if unready:
            return redirect("courses:course_check", slug=course.slug)
        return redirect("courses:course_edit", slug=course.slug)
    return render(request, "courses/course_form.html", {"form": form, "course": course, "owner": course.can_own(request.user), "course_title": title, "tab": "info", "start_form": None})


@teacher_required
@require_POST
def course_publish(request, slug):
    course = _course(request, slug)
    opening = request.POST.get("holat") == "ochiq"
    if opening and not course.is_published and "tasdiq" not in request.POST and readiness.gaps(course):
        nxt = request.POST.get("next", "")
        return redirect(reverse("courses:course_check", args=[course.slug]) + (f"?{urlencode({'next': nxt})}" if nxt else ""))
    course.is_published = opening
    course.save(update_fields=["is_published"])
    messages.success(request, get_text("course_msg.kurs_nashr_qilindi_talabalar_uni") if course.is_published
                     else get_text("course_msg.kurs_talabalardan_yashirildi_malumotlar_va"))
    if course.is_published and (n := Topic.objects.filter(module__course=course, publish_at__isnull=True).count()):
        messages.warning(request, get_text("draft.kursda_qoralama", soni=n, n=n))
        return redirect("courses:structure", slug=course.slug)
    return back(request, course)


@teacher_required
def course_check(request, slug):
    """Nashrdan oldingi tekshiruv: kamchiliklar ro'yxati (courses/readiness.py)."""
    course = _course(request, slug)
    found = readiness.gaps(course, drafts=not course.is_published)
    return render(request, "courses/course_check.html", {
        "course": course, "owner": course.can_own(request.user), "course_title": course.title, "tab": "structure",
        "gaps": found, "gap_count": readiness.count(found), "next": request.GET.get("next", ""),
    })


@teacher_required
@require_POST
def course_preview(request, slug):
    """«Talaba sifatida ko'rish»ni yoqish va tugatish (courses/preview.py)."""
    course = _course(request, slug)
    if request.POST.get("holat") == "tugat":
        preview.stop(request)
    else:
        preview.start(request, course)
    return back(request, course)


@teacher_required
@require_POST
def course_duplicate(request, slug):
    source = _course(request, slug)
    copy = duplicate_course(source, slug=unique_slug(original(source, "title")))
    messages.success(request, get_text("course_msg.nusxa_tayyor_u_qoralama_holatida"))
    return redirect("courses:structure", slug=copy.slug)


# ------------------------------------------------------------------ Tuzilish: hamma modul va mavzu bitta sahifada
@teacher_required
def structure(request, slug):
    course = _course(request, slug)
    quizzes, assignments, questions = list(course.quizzes.all()), list(course.assignments.all()), list(course.open_questions.all())

    def of(rows, **where):
        return [r for r in rows if all(getattr(r, k) == v for k, v in where.items())]

    modules = []
    for m in course.modules.prefetch_related("topics__files"):
        modules.append({
            "module": m,
            "topics": [{"topic": t, "empty": not t.has_material, "shown": t.is_open,
                        "quizzes": of(quizzes, kind="topic", topic_id=t.pk), "assignments": of(assignments, kind="topic", topic_id=t.pk),
                        "questions": of(questions, topic_id=t.pk)} for t in m.topics.all()],
            "quizzes": of(quizzes, kind="module", module_id=m.pk), "assignments": of(assignments, kind="module", module_id=m.pk),
        })
    topics = [r["topic"] for m in modules for r in m["topics"]]
    return render(request, "courses/structure.html", {
        "drafts": sum(t.is_draft for t in topics), "trash_count": course.trash.count(),
        "gap_count": readiness.count(readiness.gaps(course, drafts=False)) if modules else 0,        # qoralamalar sahifada alohida aytiladi
        "course": course, "owner": course.can_own(request.user), "course_title": course.title, "tab": "structure", "modules": modules,
        "pretest": next(iter(of(quizzes, kind="pretest")), None), "final_quiz": next(iter(of(quizzes, kind="final")), None),
        "final_project": next(iter(of(assignments, kind="final")), None),
    })


@teacher_required
@require_POST
def trial_topic(request, slug):
    """Sinov darsini tanlash. Bo'sh qiymat — sinov darsi yo'q."""
    course = _course(request, slug)
    pk = request.POST.get("mavzu", "")
    course.trial_topic = get_object_or_404(Topic, pk=pk, module__course=course) if pk.isdigit() else None
    course.save(update_fields=["trial_topic"])
    messages.success(request, get_text("trial.tanlandi", mavzu=course.trial_topic.title) if course.trial_topic else get_text("trial.olib_tashlandi"))
    return redirect("courses:structure", slug=course.slug)


@teacher_required
@require_POST
def structure_order(request, slug):
    """JSON: {"modules": [{"id": 1, "topics": [5, 3]}]} — modullar tartibi, mavzular tartibi va moduli."""
    course = _course(request, slug)
    try:
        wanted = [(int(m["id"]), [int(t) for t in m["topics"]]) for m in json.loads(request.body)["modules"]]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": get_text("course_msg.tartib_notogri_yuborildi")}, status=400)
    with transaction.atomic():
        modules = {m.pk: m for m in Module.objects.select_for_update().filter(course=course)}
        topics = {t.pk: t for t in Topic.objects.select_for_update().filter(module__course=course)}
        # ro'yxat to'liq mos kelmasa (boshqa oynada qo'shilgan/o'chirilgan) hech narsa o'zgarmaydi
        if sorted(m for m, _ in wanted) != sorted(modules) or sorted(t for _, ts in wanted for t in ts) != sorted(topics):
            return JsonResponse({"error": get_text("course_msg.kurs_boshqa_oynada_ozgargan_sahifani")}, status=409)
        for n, (module_id, topic_ids) in enumerate(wanted, start=1):
            modules[module_id].order = n
            for k, topic_id in enumerate(topic_ids, start=1):
                topics[topic_id].order, topics[topic_id].module_id = k, module_id
        Module.objects.bulk_update(modules.values(), ["order"])
        Topic.objects.bulk_update(topics.values(), ["order", "module"])
    return JsonResponse({"ok": True})


def _quick_title(request, model):
    title = " ".join(request.POST.get("title", "").split())
    limit = model._meta.get_field("title").max_length
    if not title:
        messages.warning(request, get_text("course_msg.avval_nomini_yozing"))
    elif len(title) > limit:
        messages.warning(request, get_text("course_msg.nomi_belgidan_oshmasligi_kerak", chegara=limit))
    else:
        return title
    return None


@teacher_required
@require_POST
def module_quick(request, slug):
    course = _course(request, slug)
    title = _quick_title(request, Module)
    anchor = "yangi-modul"
    if title:
        module = Module(course=course, title=title)
        auto_order(course.modules, module)
        module.save()
        anchor = f"modul-{module.pk}"
    return redirect(f"{structure_url(course)}#{anchor}")


@teacher_required
@require_POST
def topic_quick(request, pk):
    module = get_object_or_404(Module.objects.select_related("course"), pk=pk)
    get_managed(request, module.course)
    title = _quick_title(request, Topic)
    if title:
        topic = Topic(module=module, title=title, publish_at=None, announced=False)       # qoralama: tayyor bo'lgach nashr qilinadi
        auto_order(module.topics, topic)
        topic.save()
    return redirect(f"{structure_url(module.course)}#modul-{module.pk}")


@teacher_required
@require_POST
def topic_publish(request, pk):
    """Bitta bosishda ochish (holat=ochiq) yoki qoralamaga qaytarish (holat=qoralama)."""
    topic = get_object_or_404(Topic.objects.select_related("module__course"), pk=pk)
    get_managed(request, topic.module.course)
    if request.POST.get("holat") == "qoralama":
        if publishing.can_hide(topic):
            publishing.set_opening(topic, None)
            messages.success(request, get_text("draft.saqlandi", mavzu=topic.title))
        else:
            messages.warning(request, get_text("draft.yashirib_bolmaydi", mavzu=topic.title))
    elif not topic.is_open:
        publishing.set_opening(topic, timezone.now())
        messages.success(request, get_text("draft.ochildi" if topic.module.course.is_published else "draft.ochildi_kurs_yopiq", mavzu=topic.title))
    return back(request, topic)


@teacher_required
@require_POST
def topics_publish(request, slug):
    """Tayyor qoralamalarning hammasini ochadi: talabalarga bitta xabar boradi. Bo'sh va vaqti belgilangan mavzular o'zgarmaydi."""
    course = _course(request, slug)
    drafts = list(Topic.objects.filter(module__course=course, publish_at__isnull=True).prefetch_related("files", "quizzes", "assignments", "open_questions")
                  .order_by("module__order", "order", "pk"))
    ready = [t for t in drafts if not is_empty(t)]
    now = timezone.now()
    Topic.objects.filter(pk__in=[t.pk for t in ready]).update(publish_at=now, announced=False)
    for t in ready:
        t.publish_at = now
    publishing.announce(course, ready)
    if ready:
        messages.success(request, get_text("draft.hammasi_ochildi", soni=len(ready), n=len(ready)))
    if left := len(drafts) - len(ready):
        messages.warning(request, get_text("draft.boshlari_qoldi", soni=left, n=left))
    return redirect("courses:structure", slug=course.slug)


def is_empty(topic):
    """Ichida hech narsa yo'q: matn, video, fayl, test, topshiriq va savol."""
    return not (topic.has_material or topic.quizzes.all() or topic.assignments.all() or topic.open_questions.all())


def structure_url(course):
    return reverse("courses:structure", args=[course.slug])


# ------------------------------------------------------------------ O'chirish: avval nima yo'qolishi ko'rsatiladi
def _impact(**scope):
    """O'chirilganda birga yo'qoladigan narsalar: (kontent, talabalar ishi) — [(nomi, soni)], faqat noldan kattalari."""
    course, module, topic = scope.get("course"), scope.get("module"), scope.get("topic")
    item = next((x for name in ("quiz", "assignment", "question") if (x := scope.get(name))), None)
    if course:
        topics = Topic.objects.filter(module__course=course)
        items = Q(course=course)
    elif module:
        topics = module.topics.all()
        items = Q(module=module) | Q(topic__module=module)
    elif topic:
        topics = Topic.objects.filter(pk=topic.pk)
        items = Q(topic=topic)
    else:
        topics, items = Topic.objects.none(), Q(pk=item.pk)
    quizzes, assignments = Quiz.objects.filter(items), Assignment.objects.filter(items)
    questions = OpenQuestion.objects.filter(topic__in=topics)
    messages_of = Q(room__course=course) if course else Q(room__topic__in=topics)
    if item:
        quizzes, assignments, questions = [rows.filter(pk=item.pk) if name in scope else rows.none() for name, rows in (
            ("quiz", quizzes), ("assignment", assignments), ("question", OpenQuestion.objects.all()))]
        messages_of = Q(room__quiz__in=quizzes) | Q(room__assignment__in=assignments) | Q(room__open_question__in=questions)
    content = [("modul", course.modules.count() if course else 0), ("mavzu", topics.count() if not topic else 0), ("test", 0 if item else quizzes.count()),
               ("topshiriq", 0 if item else assignments.count()), ("ochiq savol", 0 if item else questions.count()),
               ("bankdagi savol", course.bank_questions.filter(archived=False).count() if course else 0)]
    work = [("yozilgan talaba", course.enrollments.count() if course else 0),
            ("test natijasi", Attempt.objects.filter(quiz__in=quizzes).count()),
            ("topshirilgan ish", Submission.objects.filter(assignment__in=assignments).count()),
            ("ochiq savolga javob", OpenAnswer.objects.filter(question__in=questions).count()),
            ("chat xabari", ChatMessage.objects.filter(messages_of).count()),
            ("mavzuni tugatgani haqida belgi", TopicProgress.objects.filter(topic__in=topics).count()),
            ("sertifikat", Certificate.objects.filter(enrollment__course=course).count() if course else 0)]
    return tuple([(tr(name, n=n), n) for name, n in rows if n] for rows in (content, work))


def _delete_page(request, obj, course, label, scope, needs_name=False, error=""):
    content, work = _impact(**{scope: obj})
    return render(request, "courses/confirm_delete.html", {
        "obj": obj, "title": excerpt(obj.text, 14) if scope == "question" else obj.title, "to_trash": scope != "course", "days": trash.DAYS, "course": course, "label": label, "content_rows": content, "work_rows": work, "needs_name": needs_name, "error": error,
        "next": request.GET.get("next", ""),
    }, status=400 if error else 200)


def _same_name(text):
    return " ".join(text.split()).casefold()


@teacher_required
def course_delete(request, slug):
    course = _course(request, slug)
    if not course.can_own(request.user):
        raise PermissionDenied
    needs_name = course.enrollments.exists()          # talabasi bor kurs bir bosishda yo'qolib ketmasin
    if request.method != "POST":
        return _delete_page(request, course, course, get_text("numbers.kurs"), "course", needs_name)
    if needs_name and _same_name(request.POST.get("nom", "")) not in [_same_name(name) for name in both(course, "title")]:
        return _delete_page(request, course, course, get_text("numbers.kurs"), "course", True, get_text("course_msg.kurs_nomi_mos_kelmadi_uni"))
    course.delete()
    messages.info(request, get_text("course_msg.kursi_ochirildi", kurs=course.title))
    return redirect("courses:course_list")


def delete_to_trash(request, obj, course, label, kind, after):
    """O'chirish: avval nima yo'qolishi ko'rsatiladi, tasdiqlansa savatga tushadi. Test, topshiriq va savol uchun ham (assessments/views.py)."""
    get_managed(request, course)
    if request.method != "POST":
        return _delete_page(request, obj, course, label, kind)
    item = trash.move(obj, request.user)
    messages.info(request, get_text("trash.tushdi", nomi=item.title, kun=trash.DAYS, n=trash.DAYS))
    return back(request, after)


@teacher_required
def module_delete(request, pk):
    module = get_object_or_404(Module.objects.select_related("course"), pk=pk)
    return delete_to_trash(request, module, module.course, get_text("build.modul"), "module", module.course)


@teacher_required
def topic_delete(request, pk):
    topic = get_object_or_404(Topic.objects.select_related("module__course"), pk=pk)
    course = topic.module.course
    return delete_to_trash(request, topic, course, get_text("talk.mavzu"), "topic", course)


# ------------------------------------------------------------------ Savat
@teacher_required
def trash_page(request, slug):
    course = _course(request, slug)
    return render(request, "courses/trash.html", {
        "course": course, "owner": course.can_own(request.user), "course_title": course.title, "tab": "structure", "rows": trash.contents(course), "days": trash.DAYS})


@teacher_required
@require_POST
def trash_restore(request, pk):
    item = get_object_or_404(TrashItem.objects.select_related("course"), pk=pk)
    course = get_managed(request, item.course)
    if reason := trash.restore(item):
        messages.warning(request, reason)
    else:
        messages.success(request, get_text("trash.qaytarildi", nomi=item.title))
    return redirect("courses:trash", slug=course.slug)
