from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import User
from accounts.permissions import teacher_required
from courses.access import can_grade
from courses.models import Course, Enrollment
from courses.services import grading_url
from design.texts import get_text, lazy_text

from . import chat, support
from .forms import PostForm, ThreadForm
from .models import ChatAttachment, ChatRoom, Notification, Post, Thread
from .notify import notify


# ------------------------------------------------------------------ Forum
@login_required
def thread_list(request):
    threads = Thread.objects.select_related("author", "course").annotate(post_count=Count("posts"))
    course_id, q = request.GET.get("kurs", ""), request.GET.get("q", "").strip()
    if course_id.isdigit():
        threads = threads.filter(course_id=course_id)
    if q:
        threads = threads.filter(Q(title__icontains=q) | Q(body__icontains=q))
    return render(request, "community/thread_list.html", {"threads": threads, "courses": Course.objects.filter(is_published=True), "q": q, "course_id": course_id})


@login_required
def thread_create(request):
    initial = {"course": request.GET["kurs"]} if request.GET.get("kurs", "").isdigit() else {}
    form = ThreadForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        thread = form.save(commit=False)
        thread.author = request.user
        thread.save()
        if thread.course and thread.course.teacher_id and thread.course.teacher_id != request.user.id:
            notify(thread.course.teacher, lazy_text("notice.forumda_yangi_savol", mavzu=thread.title, kurs=thread.course.title), thread.get_absolute_url())
        return redirect(thread)
    return render(request, "form_page.html", {"form": form, "title": get_text("talk_msg.yangi_savol_mavzu")})


@login_required
def thread_detail(request, pk):
    thread = get_object_or_404(Thread.objects.select_related("author", "course"), pk=pk)
    form = PostForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        post = form.save(commit=False)
        post.thread, post.author = thread, request.user
        post.save()
        # Savol egasiga va avval javob yozganlarga bildirishnoma
        people = {thread.author_id} | set(thread.posts.values_list("author_id", flat=True))
        people.discard(request.user.id)
        for user in User.objects.filter(pk__in=people):
            notify(user, lazy_text("notice.mavzusiga_javob_yozdi", mavzu=thread.title, ism=request.user.display_name), thread.get_absolute_url())
        messages.success(request, get_text("talk_msg.javobingiz_qoshildi"))
        return redirect(thread)
    return render(request, "community/thread_detail.html", {"thread": thread, "posts": thread.posts.select_related("author"), "form": form})


@teacher_required
@require_POST
def thread_delete(request, pk):
    """Moderatsiya: nomaqbul savolni o'qituvchi yoki administrator o'chiradi."""
    thread = get_object_or_404(Thread, pk=pk)
    thread.delete()
    messages.info(request, get_text("talk_msg.mavzu_ochirildi"))
    return redirect("community:thread_list")


@teacher_required
@require_POST
def post_delete(request, pk):
    post = get_object_or_404(Post, pk=pk)
    thread = post.thread
    post.delete()
    messages.info(request, get_text("talk_msg.javob_ochirildi"))
    return redirect(thread)


# ------------------------------------------------------------------ Bildirishnomalar
@login_required
def notifications(request):
    items = Notification.objects.filter(user=request.user)[:100]
    return render(request, "community/notifications.html", {"items": items})


@login_required
def notification_open(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    if not n.is_read:
        n.is_read = True
        n.save(update_fields=["is_read"])
    return redirect(n.url if n.url.startswith("/") else "community:notifications")


@login_required
@require_POST
def notifications_read_all(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return redirect("community:notifications")


# ------------------------------------------------------------------ Chat (real-time)
@login_required
def start_chat(request, user_id):
    other = get_object_or_404(User, pk=user_id)
    if request.user.is_platform_admin != other.is_platform_admin:        # admin bilan yozishish — «Biz bilan aloqa» orqali
        return redirect(support.desk_url(other.pk) if request.user.is_platform_admin else "community:support")
    if not chat.can_message(request.user, other):
        raise PermissionDenied
    return redirect("community:chat_room", room_id=chat.direct_room(request.user, other).pk)


@login_required
def course_chat(request, slug):
    """Kurs sahifasidagi «Savol bering» tugmasi: talabaning shu kurs bo'yicha yagona chati."""
    course = get_object_or_404(Course, slug=slug, is_published=True, enrollments__in=Enrollment.objects.current().filter(student=request.user))
    if not chat.chat_enabled():
        raise PermissionDenied
    return redirect("community:chat_room", room_id=chat.course_room(course, request.user).pk)


@login_required
def chat_file(request, pk):
    """Chat fayli. Rasm sahifada ko'rinadi, qolgan hammasi faqat yuklab olinadi (yuborilgan HTML sayt nomidan ochilmasin)."""
    attachment = get_object_or_404(ChatAttachment.objects.select_related("message__room__course__teacher"), pk=pk)
    room, user = attachment.message.room, request.user
    # chat javobgari bo'lmagan kurs o'qituvchisi ham talaba topshirgan ishni ochadi
    grader = room.kind == ChatRoom.Kind.ITEM and can_grade(user, room.course, room.student)
    if not (grader or user.pk == room.student_id or chat.can_access_room(user, room)):
        raise PermissionDenied
    try:
        stream = attachment.file.open("rb")
    except OSError as exc:
        raise Http404 from exc
    kind = attachment.image_type
    response = FileResponse(stream, as_attachment=not kind, filename=attachment.name, content_type=kind or "application/octet-stream")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=3600"
    return response


def _room_or_403(request, room_id):
    room = get_object_or_404(ChatRoom.objects.select_related("user_a", "user_b", "student", "topic", "course__teacher"), pk=room_id)
    if not chat.can_access_room(request.user, room):
        raise PermissionDenied
    return room


def _support_url(user, room):
    return support.desk_url(room.student_id) if user.is_platform_admin else "community:support"


@login_required
def open_room(request, room_id):
    """Bildirishnomadan kirish: talaba mavzuning o'zidagi chatga, o'qituvchi baholash bo'limiga, talabaning ishi yoniga o'tadi."""
    room = _room_or_403(request, room_id)
    if room.kind == ChatRoom.Kind.SUPPORT:
        return redirect(_support_url(request.user, room))
    url = None
    if request.user.pk == room.student_id:
        url = chat.lesson_url(room, request.user)
    elif room.kind != ChatRoom.Kind.DIRECT:
        url = grading_url(room.course, room.item_key or "chat", room.student_id)
    return redirect(url or reverse("community:chat_room", args=[room.pk]))


@login_required
def chat_room(request, room_id):
    room = _room_or_403(request, room_id)
    if room.kind == ChatRoom.Kind.SUPPORT:
        return redirect(_support_url(request.user, room))
    chat.mark_read(request.user, room)
    context = None
    if room.kind != ChatRoom.Kind.DIRECT and request.user.can_teach:         # o'qituvchi talabaning ishi va bahosiga o'tadi
        context = {"topic": room.topic, "course": room.course, "url": grading_url(room.course, room.item_key or "chat", room.student_id), "grading": True}
    elif room.kind == ChatRoom.Kind.COURSE:
        context = {"course": room.course, "url": room.course.get_absolute_url()}
    elif room.topic_id:
        url = room.topic.get_absolute_url()
        if room.item_key:
            url += f"#topshiriq-{room.item_key}"
        context = {"topic": room.topic, "course": room.course, "url": url}
    return render(request, "community/chat_room.html", {"room": room, "title": chat.room_title(room, request.user), "context": context})


HISTORY_PAGE = 100


@login_required
def chat_history(request, room_id):
    """HTTP orqali tarix. Parametrsiz — eng oxirgi xabarlar; ?after=<id> — shundan yangilari; ?before=<id> — shundan eskilari."""
    room = _room_or_403(request, room_id)
    after, before = (int(v) if v.isdecimal() else 0 for v in (request.GET.get("after", ""), request.GET.get("before", "")))
    qs = room.messages.select_related("sender", "topic").prefetch_related("attachments")
    if after:
        msgs, has_more = list(qs.filter(id__gt=after)[:200]), False
    else:
        if before:
            qs = qs.filter(id__lt=before)
        newest_first = list(qs.order_by("-id")[:HISTORY_PAGE + 1])
        has_more = len(newest_first) > HISTORY_PAGE
        msgs = newest_first[:HISTORY_PAGE][::-1]
    chat.mark_read(request.user, room)
    return JsonResponse({"messages": [chat.serialize(m) for m in msgs], "me": request.user.id, "has_more": has_more})


@login_required
@require_POST
def chat_send(request, room_id):
    room = _room_or_403(request, room_id)
    try:
        msg = chat.send_message(room, request.user, request.POST.get("body", ""), files=request.FILES.getlist("files"),
                                is_code=request.POST.get("code") == "1",
                                topic_id=int(topic) if (topic := request.POST.get("topic", "")).isdecimal() else None)
    except ValidationError as exc:
        return JsonResponse({"error": "; ".join(exc.messages)}, status=400)
    except PermissionDenied as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    return JsonResponse({"message": chat.serialize(msg)})
