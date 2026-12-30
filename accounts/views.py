import uuid
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.messages.views import SuccessMessageMixin
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from community.notify import notify
from courses.models import Topic
from design.texts import get_text, lazy_text, tr, word_choices
from ops import emails
from privacy.deletion import delete_account
from privacy.models import DeletionRequest

from .forms import ChangePasswordForm, NewPasswordForm, PanelUserForm, PlatformSettingsForm, ProfileForm, RegistrationForm
from .images import prepare_image
from .models import PlatformSettings, User
from .permissions import admin_required


def home(request):
    """Mehmonlar uchun landing page (bloklar admin tomonidan boshqariladi; kirish formasi shu yerda), kirganlar uchun panel."""
    user = request.user
    if not user.is_authenticated:
        return render(request, "landing.html")

    from assessments.models import Submission
    from assessments.desk import pending_count
    from assessments.plagiarism import open_groups
    from courses import today
    from courses.access import only_visible
    from courses.models import Course, Enrollment
    from courses.services import course_progress
    from gamification.models import BADGE_LINKS, UserBadge

    ctx = {}
    if user.is_student:
        enrollments = list(Enrollment.objects.current().filter(student=user).select_related("course__teacher"))
        for e in enrollments:
            e.done, e.total, e.percent = course_progress(user, e.course)
        enrolled = set(Enrollment.objects.filter(student=user).values_list("course_id", flat=True))      # chiqarilgan kurs tavsiya qilinmaydi
        ctx.update(
            enrollments=enrollments, today=today.for_student(user, enrollments),
            badges=UserBadge.objects.filter(user=user).select_related("course", *BADGE_LINKS)[:12],
            suggestions=Course.objects.public().exclude(pk__in=enrolled)[:4],
        )
    elif user.can_teach:
        courses = Course.objects.managed_by(user)
        ctx["courses"] = courses.annotate(student_count=Count("enrollments", filter=Q(enrollments__access="open"), distinct=True))
        ctx["pending_submissions"] = (
            only_visible(Submission.objects.filter(status="submitted", assignment__course__in=courses), user, "assignment__course")
            .select_related("student", "assignment__course").order_by("submitted_at")[:8]
        )
        ctx["pending_count"] = pending_count(user)
        ctx["open_flags"] = open_groups(user)
    if user.is_platform_admin:
        ctx["pending_teachers"] = User.objects.filter(role=User.Role.TEACHER, approval_status="pending").count()
    return render(request, "home_dashboard.html", ctx)


def register(request):
    """?next= — ro'yxatdan o'tgach qaytiladigan sahifa (masalan, mehmon ko'rib turgan kurs)."""
    nxt = request.GET.get("next", "")
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        nxt = ""
    if request.user.is_authenticated:
        return redirect(nxt or "home")
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        if emails.send_confirmation(request, user):
            messages.info(request, get_text("account_msg.email_link_sent", email=user.email))
        if user.is_teacher:
            for admin in User.objects.filter(role=User.Role.ADMIN, is_active=True):
                notify(admin, lazy_text("notice.yangi_oqituvchi_arizasi_tasdiq_kutmoqda", ism=user.display_name, login=user.username), reverse("accounts:admin_panel"))
            messages.success(request, get_text("account_msg.arizangiz_qabul_qilindi_administrator_tasdiql"))
            return redirect("accounts:login")
        login(request, user)
        messages.success(request, get_text("account_msg.royxatdan_muvaffaqiyatli_otdingiz"))
        return redirect(nxt or "home")
    return render(request, "accounts/register.html", {"form": form, "next": nxt})


class NewPasswordView(SuccessMessageMixin, auth_views.PasswordResetConfirmView):
    """Emaildagi bir martalik havola orqali yangi parol o'rnatish."""

    template_name = "accounts/password_reset_confirm.html"
    form_class = NewPasswordForm
    success_url = reverse_lazy("accounts:login")

    def form_valid(self, form):
        emails.confirm(self.user)                       # havola shu emailga borgan, demak email egasiniki
        return super().form_valid(form)

    def get_success_message(self, cleaned_data):
        return tr("Parol yangilandi. Endi yangi parol bilan kiring.")


class ChangePasswordView(SuccessMessageMixin, auth_views.PasswordChangeView):
    template_name = "accounts/password_change.html"
    form_class = ChangePasswordForm
    success_url = reverse_lazy("accounts:profile")

    def get_success_message(self, cleaned_data):
        return tr("Parol almashtirildi.")


@login_required
def profile_edit(request):
    form = ProfileForm(request.POST or None, request.FILES or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        person = form.save()
        messages.success(request, get_text("account_msg.profil_yangilandi"))
        if "email" in form.changed_data and emails.send_confirmation(request, person):
            messages.info(request, get_text("account_msg.email_link_sent", email=person.email))
        return redirect("accounts:profile")
    return render(request, "accounts/profile_edit.html", {"form": form})


@login_required
def profile_public(request, username):
    from courses.models import Certificate
    from gamification.models import BADGE_LINKS, UserBadge

    person = get_object_or_404(User, username=username, is_active=True, approval_status="approved")
    from community import chat as chat_service
    certs = Certificate.objects.filter(enrollment__student=person).select_related("enrollment__course")
    return render(request, "accounts/profile_public.html", {
        "person": person, "badges": UserBadge.objects.filter(user=person).select_related("course", *BADGE_LINKS), "certs": certs,
        "own": person.pk == request.user.pk,
        "chat_allowed": request.user.is_authenticated and chat_service.can_message(request.user, person),
    })


# ------------------------------------------------------------------ Boshqaruv (administrator)
@admin_required
def admin_panel(request):
    """Umumiy sahifa: e'tibor kerak bo'lgan ishlar, tezkor amallar va raqamlar."""
    if any(request.GET.get(k) for k in ("rol", "holat", "q")):          # eski havolalar: ro'yxat endi alohida sahifada
        return redirect(f"{reverse('accounts:users')}?{request.GET.urlencode()}")

    from assessments.models import OpenAnswer, Submission
    from assessments.desk import pending_count
    from assessments.plagiarism import open_groups
    from community import support
    from courses.models import Course, Enrollment
    from design.models import FormSubmission
    from ops.models import SiteError

    week_ago = timezone.now() - timedelta(days=7)
    todo = [
        {"icon": "🎧", "count": (n := support.unread_count(request.user)), "label": tr("ta suhbatda o'qilmagan xabar bor", n=n), "url": reverse("community:support")},
        {"icon": "📤", "count": (n := Submission.objects.filter(status="submitted").count()), "label": tr("ta topshiriq tekshirilmagan", n=n), "url": reverse("home")},
        {"icon": "🛡️", "count": (n := open_groups(request.user)), "label": tr("ta plagiat ogohlantirishi ko'rilmagan", n=n),
         "url": reverse("assessments:plagiarism_list")},
        {"icon": "📥", "count": (n := FormSubmission.objects.filter(created_at__gte=week_ago).count()), "label": tr("ta forma javobi keldi (oxirgi 7 kun)", n=n),
         "url": reverse("admin:design_formsubmission_changelist")},
        {"icon": "🗑️", "count": (n := DeletionRequest.objects.filter(status="pending").count()), "label": tr("ta hisobni o'chirish so'rovi", n=n), "url": reverse("privacy:requests")},
        {"icon": "🚨", "count": (n := SiteError.objects.filter(is_open=True).count()), "label": tr("ta server xatosi ochiq turibdi", n=n), "url": reverse("ops:server")},
    ]
    waiting = list(OpenAnswer.objects.filter(status="submitted").order_by().values("question", topic=F("question__topic")).annotate(n=Count("pk"))[:5])
    topics = Topic.everything.in_bulk([row["topic"] for row in waiting])
    todo += [
        {"icon": "✍️", "count": row["n"], "label": tr("ta javob baholanmagan: {mavzu}", n=row["n"], mavzu=topics[row["topic"]].title),
         "url": reverse("assessments:open_question_answers", args=[row["question"]])}
        for row in waiting
    ]
    return render(request, "accounts/admin_panel.html", {
        "pending": User.objects.filter(role=User.Role.TEACHER, approval_status=User.Approval.PENDING).order_by("date_joined"),
        "todo": [t for t in todo if t["count"]],
        "stats": {
            "students": User.objects.filter(role=User.Role.STUDENT).count(),
            "teachers": User.objects.filter(role=User.Role.TEACHER, approval_status="approved").count(),
            "courses": Course.objects.count(), "enrollments": Enrollment.objects.count(),
            "completed": Enrollment.objects.filter(status="completed").count(),
            "submissions": Submission.objects.count(),
        },
    })


@admin_required
def users(request):
    people = User.objects.all().order_by("-date_joined", "-pk")
    role, status, q = request.GET.get("rol", ""), request.GET.get("holat", ""), request.GET.get("q", "").strip()
    if role in User.Role.values:
        people = people.filter(role=role)
    if status == "blocked":
        people = people.filter(is_active=False)
    elif status in User.Approval.values:
        people = people.filter(approval_status=status)
    for word in q.split():                                              # «Ali Valiyev» ism va familiya bo'yicha ham topiladi
        people = people.filter(Q(username__icontains=word) | Q(first_name__icontains=word) | Q(last_name__icontains=word) | Q(email__icontains=word))
    query = request.GET.copy()
    query.pop("sahifa", None)
    return render(request, "accounts/users.html", {
        "page": Paginator(people, 30).get_page(request.GET.get("sahifa")), "query": query.urlencode(),
        "role": role, "status": status, "q": q, "roles": word_choices(User.Role.choices),
    })


@admin_required
def user_create(request):
    form = PanelUserForm(request.POST or None, initial={"role": request.GET.get("rol") or User.Role.STUDENT})
    if request.method == "POST" and form.is_valid():
        person = form.save()
        messages.success(request, tr("{ism} qo'shildi. Login: {login}", ism=person.display_name, login=person.username))
        return redirect("accounts:users")
    return render(request, "accounts/user_form.html", {"form": form, "person": None, "extra": []})


@admin_required
def user_edit(request, pk):
    from design.models import FormFieldDef

    person = get_object_or_404(User, pk=pk)
    name = person.display_name
    form = PanelUserForm(request.POST or None, instance=person, editor=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        if person.pk == request.user.pk:
            update_session_auth_hash(request, person)                   # o'z parolini almashtirgan admin chiqib ketmasin
        messages.success(request, tr("{ism}: ma'lumotlari saqlandi.", ism=person.display_name))
        return redirect("accounts:users")
    labels = dict(FormFieldDef.objects.filter(form__purpose__in=["register", "profile"]).values_list("key", "label"))
    extra = [(tr(labels.get(k, k)), ", ".join(map(str, v)) if isinstance(v, list) else v) for k, v in (person.extra_data or {}).items()]
    return render(request, "accounts/user_form.html", {"form": form, "person": person, "name": name, "extra": extra})


@admin_required
def settings_update(request):
    form = PlatformSettingsForm(request.POST or None, instance=PlatformSettings.get())
    if request.method == "POST" and form.is_valid():
        form.save()
        on = form.cleaned_data["progressive_learning"]
        messages.success(request, tr("Sozlamalar saqlandi. Progressiv o'qitish: YOQILGAN.") if on else tr("Sozlamalar saqlandi. Progressiv o'qitish: O'CHIRILGAN."))
        return redirect("accounts:settings_update")
    return render(request, "accounts/settings.html", {"form": form})


@admin_required
@require_POST
def user_action(request, pk, action):
    back = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        back = reverse("accounts:users")
    target = get_object_or_404(User, pk=pk)
    if target.pk == request.user.pk:
        messages.error(request, tr("O'zingiz ustida bu amalni bajarib bo'lmaydi."))
        return redirect(back)
    name = target.display_name
    if action == "approve":
        target.approval_status = User.Approval.APPROVED
        target.save(update_fields=["approval_status"])
        notify(target, lazy_text("notice.profilingiz_administrator_tomonidan_tasdiqlan"), "/")
        messages.success(request, tr("{ism} tasdiqlandi.", ism=name))
    elif action == "reject":
        target.approval_status = User.Approval.REJECTED
        target.save(update_fields=["approval_status"])
        messages.info(request, tr("{ism} arizasi rad etildi.", ism=name))
    elif action == "block":
        target.is_active = False
        target.save(update_fields=["is_active"])
        messages.info(request, tr("{ism} bloklandi.", ism=name))
    elif action == "unblock":
        target.is_active = True
        target.save(update_fields=["is_active"])
        messages.success(request, tr("{ism} blokdan chiqarildi.", ism=name))
    elif action == "delete":
        delete_account(target, request.user)
        messages.info(request, tr("{ism} tizimdan o'chirildi.", ism=name))
    else:
        messages.error(request, tr("Noma'lum amal."))
    return redirect(back)


# ------------------------------------------------------------------ Rasm yuklash (rich text editor uchun)
@login_required
@require_POST
def upload_image(request):
    f = request.FILES.get("image")
    if not f:
        return JsonResponse({"error": get_text("account_msg.rasm_tanlanmagan")}, status=400)
    try:
        content, ext = prepare_image(f)
    except ValidationError as e:
        return JsonResponse({"error": e.messages[0]}, status=400)
    name = default_storage.save(f"uploads/rich/{uuid.uuid4().hex}{ext}", content)  # kengaytma formatdan olinadi
    return JsonResponse({"url": default_storage.url(name)})


# ------------------------------------------------------------------ Chat yo'naltirish (admin)
@admin_required
def chat_routing(request):
    """Talabalarning kurs bo'yicha chat xabarlari kimga borishini admin belgilaydi."""
    from courses.models import Course

    staff = User.objects.filter(role__in=[User.Role.TEACHER, User.Role.ADMIN], is_active=True, approval_status="approved").order_by("role", "last_name", "username")
    rows = []
    for course in Course.objects.select_related("teacher").prefetch_related("chat_responders"):
        rows.append({"course": course, "selected": {u.id for u in course.chat_responders.all()}})
    return render(request, "accounts/chat_routing.html", {"rows": rows, "staff": staff})


@admin_required
@require_POST
def chat_routing_update(request, course_id):
    from courses.models import Course

    course = get_object_or_404(Course, pk=course_id)
    ids = [int(i) for i in request.POST.getlist("responders") if i.isdigit()]
    allowed = User.objects.filter(pk__in=ids, role__in=[User.Role.TEACHER, User.Role.ADMIN], is_active=True)
    course.chat_responders.set(allowed)
    messages.success(request, tr("«{kurs}» chat javobgarlari yangilandi.", kurs=course.title) if allowed else
                     tr("«{kurs}»: javobgar tanlanmadi — xabarlar kurs o'qituvchisiga boradi.", kurs=course.title))
    return redirect("accounts:chat_routing")
