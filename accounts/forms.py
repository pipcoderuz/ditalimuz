from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, PasswordResetForm, SetPasswordForm, UserCreationForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.urls import reverse
from django.utils.functional import Promise
from django.utils.html import format_html

from design.texts import get_text, tr, word_choices
from ops import guard
from ops.emails import email_taken
from privacy.models import Consent, Policy

from .images import prepare_image
from .models import PlatformSettings, User


class StyledMixin:
    """Barcha maydonlarga Tailwind/Flowbite sinflarini qo'shadi."""

    def style_fields(self):
        for field in self.fields.values():
            w = field.widget
            if isinstance(field.help_text, Promise):
                field.help_text = str(field.help_text)       # Django'ning parol izohi HTML ro'yxat: kechiktirilgan holda teglari matn bo'lib chiqadi
            for name in ("placeholder", "aria-label"):
                if getattr(w, "attrs", None) and w.attrs.get(name):
                    w.attrs[name] = tr(w.attrs[name])
            if getattr(w, "attrs", None) is None or "data-rich" in w.attrs:
                continue
            if isinstance(field, forms.ChoiceField) and not isinstance(field, forms.ModelChoiceField) and not callable(field.choices):
                field.choices = word_choices(field.choices)      # "Talaba", "ZIP fayl yuklash" kabi variantlar joriy tilda
            if isinstance(w, forms.CheckboxInput):
                css = "checkbox"
            elif isinstance(w, (forms.RadioSelect, forms.CheckboxSelectMultiple)):
                css = "checkbox"
            elif isinstance(w, forms.FileInput):
                css = "file-input"
            else:
                css = "input"
            w.attrs["class"] = f"{w.attrs.get('class', '')} {css}".replace(" input input", " input").strip()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style_fields()


def gender_field():
    """Ixtiyoriy: statistikada qizlar va o'g'il bolalar natijasini ajratib ko'rish uchun."""
    return forms.ChoiceField(label="Jinsi", choices=[("", "Ko'rsatilmagan"), *User.Gender.choices], required=False,
                             help_text="Ixtiyoriy. Faqat o'qituvchi va administrator statistikasida ishlatiladi.")


class UniqueEmailMixin:
    """Yangi yoki almashtirilgan email boshqa hisobda bo'lmasin. O'zgarmagan (avvaldan takrorlangan) email saqlashga xalaqit bermaydi."""

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip()
        if email.casefold() != (self.initial.get("email") or "").strip().casefold() and email_taken(email, exclude=self.instance):
            raise ValidationError(get_text("account_msg.email_taken"), code="email_taken")
        return email


BootstrapMixin = StyledMixin  # eski nom (boshqa ilovalardagi importlar uchun)


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        kwargs.setdefault("format", "%Y-%m-%d")
        super().__init__(**kwargs)


class LoginForm(StyledMixin, AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = get_text("login.username")
        self.fields["password"].label = get_text("login.password")

    def _check_guard(self):
        """Ko'p xato urinishdan keyin parol tekshirilmaydi, to'g'risi ham."""
        if self.request and (wait := guard.minutes_left(self.request, self.cleaned_data.get("username"))):
            raise ValidationError(get_text("account_msg.too_many_tries", daqiqa=wait), code="too_many")

    def clean(self):
        self._check_guard()
        try:
            return super().clean()
        except ValidationError:
            self._check_guard()
            username, password = self.cleaned_data.get("username"), self.cleaned_data.get("password")
            user = User.objects.filter(username=username).first() if username else None
            if user and not user.is_active and password and user.check_password(password):
                raise ValidationError(get_text("account_msg.hisobingiz_bloklangan_administrator_bilan_bog"), code="blocked")
            raise

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if user.approval_status == User.Approval.PENDING:
            raise ValidationError(
                get_text("account_msg.profilingiz_administrator_tomonidan_tasdiqlan"), code="pending"
            )
        if user.approval_status == User.Approval.REJECTED:
            raise ValidationError(get_text("account_msg.arizangiz_administrator_tomonidan_rad_etilgan"), code="rejected")


class ResetRequestForm(StyledMixin, PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].label = "Email"

    def save(self, *args, **kwargs):
        if guard.allow("parol-tiklash", self.cleaned_data["email"].strip(), 5):       # birovning pochtasini xatga to'ldirib bo'lmasin
            super().save(*args, **kwargs)


class NewPasswordForm(StyledMixin, SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_password1"].label = "Yangi parol"
        self.fields["new_password2"].label = "Yangi parolni takrorlang"


class ChangePasswordForm(StyledMixin, PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["old_password"].label = "Joriy parol"
        self.fields["new_password1"].label = "Yangi parol"
        self.fields["new_password2"].label = "Yangi parolni takrorlang"


def _dynamic_mixin():
    from design.dynamic import DynamicFormMixin

    return DynamicFormMixin


class RegistrationForm(UniqueEmailMixin, StyledMixin, UserCreationForm):
    ROLE_CHOICES = [(User.Role.STUDENT, "Talaba"), (User.Role.TEACHER, "O'qituvchi (admin tasdig'i kerak)")]
    role = forms.ChoiceField(label="Men —", choices=ROLE_CHOICES, initial=User.Role.STUDENT)
    first_name = forms.CharField(label="Ism", max_length=60)
    last_name = forms.CharField(label="Familiya", max_length=60)
    email = forms.EmailField(label="Email")
    gender = gender_field()

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("role", "username", "first_name", "last_name", "email", "gender")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Login"
        self._dyn = _dynamic_mixin()
        self._dyn_obj = type("Dyn", (self._dyn,), {"dynamic_purpose": "register"})()
        self._dyn_obj.fields = self.fields
        self._dyn_obj.style_fields = self.style_fields
        self._dyn_obj._load_dynamic(role=None)
        self._add_consent()
        self.style_fields()

    def _add_consent(self):
        """Rozilik belgisi: faqat maxfiylik matni nashr qilingan bo'lsa (privacy/)."""
        self.policy = Policy.current()
        if self.policy:
            before, _, after = get_text("register.consent").partition("{havola}")
            # yangi oynada: to'ldirilayotgan forma yo'qolmasin
            label = format_html('{}<a class="link" href="{}" target="_blank" rel="noopener">{}</a>{}', before, reverse("privacy:policy"), get_text("privacy.title"), after)
            self.fields["consent"] = forms.BooleanField(label=label, error_messages={"required": get_text("register.consent_required")})

    def clean(self):
        data = super().clean()
        if data.get("role"):
            self._dyn_obj.cleaned_data = data
            self._dyn_obj.add_error = self.add_error
            self._dyn_obj.clean_dynamic_required(data["role"])
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        role = self.cleaned_data["role"]
        # Faqat talaba yoki o'qituvchi tanlash mumkin; admin rolini ro'yxatdan olib bo'lmaydi
        user.role = User.Role.TEACHER if role == User.Role.TEACHER else User.Role.STUDENT
        user.approval_status = User.Approval.PENDING if user.role == User.Role.TEACHER else User.Approval.APPROVED
        user.is_staff = user.is_superuser = False
        self._dyn_obj.cleaned_data = self.cleaned_data
        user.extra_data = self._dyn_obj.dynamic_values(user.role)
        if commit:
            user.save()
            if self.policy:
                Consent.objects.create(user=user, policy=self.policy)
        return user


class ProfileForm(UniqueEmailMixin, StyledMixin, forms.ModelForm):
    gender = gender_field()

    class Meta:
        model = User
        fields = ("first_name", "last_name", "avatar", "email", "gender", "phone", "github_username", "bio")
        widgets = {"bio": forms.Textarea(attrs={"rows": 3})}
        labels = {"first_name": "Ism", "last_name": "Familiya", "email": "Email"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._dyn_obj = type("Dyn", (_dynamic_mixin(),), {"dynamic_purpose": "profile"})()
        self._dyn_obj.fields = self.fields
        self._dyn_obj.style_fields = self.style_fields
        self._dyn_obj._load_dynamic(role=self.instance.role, stored=self.instance.extra_data or {})
        self.style_fields()

    def clean_avatar(self):
        avatar = self.cleaned_data.get("avatar")
        if not isinstance(avatar, UploadedFile):   # o'zgarmagan yoki olib tashlangan
            return avatar
        content, ext = prepare_image(avatar, max_side=512)
        content.name = f"avatar{ext}"
        return content

    def clean(self):
        data = super().clean()
        self._dyn_obj.cleaned_data = data
        self._dyn_obj.add_error = self.add_error
        self._dyn_obj.clean_dynamic_required(self.instance.role)
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        self._dyn_obj.cleaned_data = self.cleaned_data
        stored = dict(user.extra_data or {})
        stored.update(self._dyn_obj.dynamic_values(user.role))
        user.extra_data = stored
        if commit:
            user.save()
        return user


class PanelUserForm(UniqueEmailMixin, StyledMixin, forms.ModelForm):
    """Boshqaruvda foydalanuvchi qo'shish va tahrirlash."""

    gender = gender_field()
    new_password = forms.CharField(label="Yangi parol", required=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    class Meta:
        model = User
        fields = ("role", "username", "first_name", "last_name", "email", "gender", "phone")
        labels = {"username": "Login", "first_name": "Ism", "last_name": "Familiya", "email": "Email"}
        help_texts = {"username": "Lotin harflari, raqamlar va @ . + - _ belgilari."}

    def __init__(self, *args, editor=None, **kwargs):
        super().__init__(*args, **kwargs)
        password = self.fields["new_password"]
        if self.instance.pk:
            password.help_text = "O'zgartirmasangiz, bo'sh qoldiring."
        else:
            password.label, password.required = "Parol", True
            password.help_text = "Kamida 8 ta belgi. Uni foydalanuvchiga o'zingiz yetkazasiz."
        if editor and editor.pk == self.instance.pk:       # admin o'zini huquqsiz qoldirmasin
            self.fields["role"].disabled = True
            self.fields["role"].help_text = "O'z rolingizni o'zgartira olmaysiz."

    def clean(self):
        data = super().clean()
        if data.get("new_password"):
            try:
                validate_password(data["new_password"], self.instance)
            except ValidationError as e:
                self.add_error("new_password", e)
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        if "role" in self.changed_data and user.role != User.Role.ADMIN:
            user.is_staff = user.is_superuser = False      # aks holda User.save() rolni yana Administrator qiladi
        if self.cleaned_data.get("new_password"):
            user.set_password(self.cleaned_data["new_password"])
        if commit:
            user.save()
        return user


class PlatformSettingsForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = PlatformSettings
        fields = ("progressive_learning", "plagiarism_threshold", "chat_enabled", "forum_enabled")

    def clean_plagiarism_threshold(self):
        value = self.cleaned_data["plagiarism_threshold"]
        if not 1 <= value <= 100:
            raise ValidationError(tr("1 dan 100 gacha bo'lishi kerak."))
        return value
