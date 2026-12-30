from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import PlatformSettings, User
from accounts.permissions import teacher_required
from courses.access import can_grade
from courses.models import Course, Enrollment
from courses.services import grading_url
from design.texts import get_text, lazy_text
from ops.files import attachment_response

from . import chat, support
from .forms import PostForm, ThreadForm
from .models import ChatAttachment, ChatRoom, Notification, Post, Thread
from .notify import notify


def _closed(request):
    """Yopilgan yozishma (forum, eski shaxsiy chat) havolasi bosilsa: xato sahifasi emas, hozir yoziladigan joy ochiladi."""
    messages.info(request, get_text("talk_msg.closed"))
    return redirect("community:support")


# ------------------------------------------------------------------ Forum
def forum_page(view):
    """Forumda talabalar bir-biriga ham yoza oladi, shuning uchun uni administrator yoqadi (PlatformSettings.forum_enabled)."""
    @wraps(view)
    def inner(request, *args, **kwargs):
        return view(request, *args, **kwargs) if PlatformSettings.get().forum_enabled else _closed(request)
    return inner


def _threads(request):
    """Yopiq kurs savollarini begonalar ko'rmaydi."""
    return Thread.objects.filter(Q(course=None) | Q(course__in=Course.objects.visible_to(request.user))).select_related("author", "course")


@login_required
@forum_page
def thread_list(request):
    threads = _threads(request).annotate(post_count=Count("posts"))
    course_id, q = request.GET.get("kurs", ""), request.GET.get("q", "").strip()
    if course_id.isdigit():
        threads = threads.filter(course_id=course_id)
    if q:
        threads = threads.filter(Q(title__icontains=q) | Q(body__icontains=q))
    return render(request, "community/thread_list.html", {"threads": threads, "courses": Course.objects.visible_to(request.user).filter(is_published=True), "q": q, "course_id": course_id})


@login_required
@forum_page
def thread_create(request):
    initial = {"course": request.GET["kurs"]} if request.GET.get("kurs", "").isdigit() else {}
    form = ThreadForm(request.POST or None, initial=initial, user=request.user)
    if request.method == "POST" and form.is_valid():
        thread = form.save(commit=False)
        thread.author = request.user
        thread.save()
        if thread.course and thread.course.teacher_id and thread.course.teacher_id != request.user.id:
            notify(thread.course.teacher, lazy_text("notice.forumda_yangi_savol", mavzu=thread.title, kurs=thread.course.title), thread.get_absolute_url())
        return redirect(thread)
    return render(request, "form_page.html", {"form": form, "title": get_text("talk_msg.yangi_savol_mavzu")})


@login_required
@forum_page
def thread_detail(request, pk):
    thread = get_object_or_404(_threads(request), pk=pk)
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
@forum_page
def thread_delete(request, pk):
    """Moderatsiya: nomaqbul savolni o'qituvchi yoki administrator o'chiradi."""
    thread = get_object_or_404(Thread, pk=pk)
    thread.delete()
    messages.info(request, get_text("talk_msg.mavzu_ochirildi"))
    return redirect("community:thread_list")


@teacher_required
@require_POST
@forum_page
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
    """«Xabar yozish»: shaxsiy yozishma faqat «Biz bilan aloqa»da."""
    other = get_object_or_404(User, pk=user_id)
    if request.user.is_platform_admin == other.is_platform_admin:
        return _closed(request)
    return redirect(support.desk_url(other.pk) if request.user.is_platform_admin else "community:support")


@login_required
def course_chat(request, slug):
    """Kurs sahifasidagi «Savol bering» tugmasi: talabaning shu kurs bo'yicha yagona chati."""
    course = get_object_or_404(Course, slug=slug, is_published=True, enrollments__in=Enrollment.objects.current().filter(student=request.user))
    if not chat.chat_enabled():
        raise PermissionDenied
    return redirect("community:chat_room", room_id=chat.course_room(course, request.user).pk)


@login_required
def chat_file(request, pk):
    """Chat fayli."""
    attachment = get_object_or_404(ChatAttachment.objects.select_related("message__room__course__teacher"), pk=pk)
    room, user = attachment.message.room, request.user
    # chat javobgari bo'lmagan kurs o'qituvchisi ham talaba topshirgan ishni ochadi
    grader = room.kind == ChatRoom.Kind.ITEM and can_grade(user, room.course, room.student)
    if not (grader or user.pk == room.student_id or chat.can_access_room(user, room)):
        raise PermissionDenied
    return attachment_response(request, attachment)


def _room_or_403(request, room_id):
    room = get_object_or_404(ChatRoom.objects.select_related("student", "topic", "course__teacher"), pk=room_id)
    if not chat.can_access_room(request.user, room):
        raise PermissionDenied
    return room


def _moved(request, room_id):
    """Xonaning o'z sahifasi bo'lmasa — uning o'rnidagi sahifa: «Biz bilan aloqa» yoki yopilgan shaxsiy yozishma."""
    room = ChatRoom.objects.filter(pk=room_id, kind__in=[ChatRoom.Kind.SUPPORT, ChatRoom.Kind.DIRECT]).first()
    if room is None:
        return None
    if room.kind == ChatRoom.Kind.DIRECT:
        return _closed(request)
    if not chat.can_access_room(request.user, room):
        raise PermissionDenied
    return redirect(support.desk_url(room.student_id) if request.user.is_platform_admin else "community:support")


@login_required
def open_room(request, room_id):
    """Bildirishnomadan kirish: talaba mavzuning o'zidagi chatga, o'qituvchi baholash bo'limiga, talabaning ishi yoniga o'tadi."""
    if moved := _moved(request, room_id):
        return moved
    room = _room_or_403(request, room_id)
    if request.user.pk == room.student_id:
        url = chat.lesson_url(room, request.user)
    else:
        url = grading_url(room.course, room.item_key or "chat", room.student_id)
    return redirect(url or reverse("community:chat_room", args=[room.pk]))


@login_required
def chat_room(request, room_id):
    if moved := _moved(request, room_id):
        return moved
    room = _room_or_403(request, room_id)
    chat.mark_read(request.user, room)
    context = None
    if request.user.can_teach:         # o'qituvchi talabaning ishi va bahosiga o'tadi
        context = {"topic": room.topic, "course": room.course, "url": grading_url(room.course, room.item_key or "chat", room.student_id), "grading": True}
    elif room.kind == ChatRoom.Kind.COURSE:
        context = {"topic": None, "course": room.course, "url": room.course.get_absolute_url(), "grading": False}
    elif room.topic_id:
        url = room.topic.get_absolute_url()
        if room.item_key:
            url += f"#topshiriq-{room.item_key}"
        context = {"topic": room.topic, "course": room.course, "url": url, "grading": False}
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
