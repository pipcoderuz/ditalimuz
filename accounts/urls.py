from django.conf import settings
from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from design import panel_views

from . import views
from .forms import ChangePasswordForm, LoginForm, NewPasswordForm, ResetRequestForm

app_name = "accounts"

urlpatterns = [
    path("accounts/login/", auth_views.LoginView.as_view(template_name="accounts/login.html", authentication_form=LoginForm), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/register/", views.register, name="register"),
    path("accounts/parol/tiklash/", auth_views.PasswordResetView.as_view(
        template_name="accounts/password_reset.html", form_class=ResetRequestForm,
        email_template_name="accounts/email/password_reset.txt", subject_template_name="accounts/email/password_reset_subject.txt",
        success_url=reverse_lazy("accounts:password_reset_done"), extra_context={"mail_ready": settings.EMAIL_READY}), name="password_reset"),
    path("accounts/parol/tiklash/yuborildi/", auth_views.PasswordResetDoneView.as_view(
        template_name="accounts/password_reset_done.html"), name="password_reset_done"),
    path("accounts/parol/tiklash/<uidb64>/<token>/", views.NewPasswordView.as_view(), name="password_reset_confirm"),
    path("accounts/parol/almashtirish/", views.ChangePasswordView.as_view(), name="password_change"),
    path("accounts/profile/", views.profile_edit, name="profile"),
    path("profil/<str:username>/", views.profile_public, name="profile_public"),
    path("boshqaruv/", views.admin_panel, name="admin_panel"),
    path("boshqaruv/sozlamalar/", views.settings_update, name="settings_update"),
    path("boshqaruv/chat/", views.chat_routing, name="chat_routing"),
    path("boshqaruv/chat/<int:course_id>/", views.chat_routing_update, name="chat_routing_update"),
    path("boshqaruv/foydalanuvchilar/", views.users, name="users"),
    path("boshqaruv/foydalanuvchilar/yangi/", views.user_create, name="user_create"),
    path("boshqaruv/foydalanuvchilar/<int:pk>/", views.user_edit, name="user_edit"),
    path("boshqaruv/dizayn/", panel_views.theme, name="design_center"),
    path("yuklash/rasm/", views.upload_image, name="upload_image"),
    path("boshqaruv/foydalanuvchi/<int:pk>/<str:action>/", views.user_action, name="user_action"),
]
