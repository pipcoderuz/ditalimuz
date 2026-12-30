"""Kurs yaratish/tahrirlash formasi: maydonlari admin sozlagan ro'yxatdan (design/course_form.py) yig'iladi."""
import uuid
from pathlib import PurePath

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import UploadedFile
from django.db.models import Q

from accounts.forms import DateInput, StyledMixin
from accounts.images import prepare_image
from accounts.models import User
from accounts.richtext import RichTextFormField, html_to_plain
from design import course_form as cf
from design.bilingual import SUFFIX, BilingualFormMixin, original
from design.dynamic import PREFIX, build_field, serialize
from design.models import FormFieldDef
from design.texts import get_text, tr, word

from .models import Course

T = FormFieldDef.Type
TEXT_TYPES = (T.TEXT, T.TEXTAREA, T.RICHTEXT)
MAX_FILE_MB = 30
# HTML, SVG kabi brauzerda skript ishga tushira oladigan fayllar saytning o'z manzilidan ochilmasin
FILE_EXTENSIONS = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "txt", "csv", "zip", "rar", "7z",
                   "jpg", "jpeg", "png", "gif", "webp", "mp3", "mp4", "webm", "py", "ipynb", "epub"}


class PlainTextField(forms.CharField):
    """Oddiy matn. Brauzer qator belgilarini o'zgartirgani «foydalanuvchi tahrirladi» deb hisoblanmaydi."""

    def __init__(self, *, multiline=False, **kwargs):
        kwargs.setdefault("widget", forms.Textarea(attrs={"rows": 4}) if multiline else forms.TextInput())
        super().__init__(**kwargs)
        self.multiline = multiline

    def has_changed(self, initial, data):
        def norm(v):
            v = str(v or "").replace("\r\n", "\n").strip()
            return v if self.multiline else " ".join(v.split())
        return norm(initial) != norm(data)


class StoredFile:
    """Avval yuklangan fayl: vidjetda havola bo'lib ko'rinadi."""

    def __init__(self, value):
        self.name, self.url = value.get("name", ""), cf.file_url(value)

    def __str__(self):
        return self.name


class ExtraFileField(forms.FileField):
    def __init__(self, *, image=False, **kwargs):
        super().__init__(widget=forms.ClearableFileInput(attrs={"accept": "image/*"} if image else {}), max_length=200, **kwargs)
        self.image = image

    def clean(self, data, initial=None):
        f = super().clean(data, initial)
        if not isinstance(f, UploadedFile):
            return f
        if self.image:
            content, ext = prepare_image(f)
            content.name = PurePath(f.name).stem + ext
            return content
        if PurePath(f.name).suffix.lower().lstrip(".") not in FILE_EXTENSIONS:
            raise ValidationError(get_text("course_msg.bu_turdagi_fayl_qabul_qilinmaydi"))
        if f.size > MAX_FILE_MB * 1024 * 1024:
            raise ValidationError(get_text("course_msg.fayl_hajmi_mb_dan_oshmasligi", chegara=MAX_FILE_MB))
        return f


def _store(f):
    path = default_storage.save(f"courses/{uuid.uuid4().hex}{PurePath(f.name).suffix.lower()}", f)
    return {"file": path, "name": PurePath(f.name).name}


class CourseForm(BilingualFormMixin, StyledMixin, forms.ModelForm):
    class Meta:
        model = Course
        fields = ("title", "title_ru", "description", "description_ru", "start_date", "end_date", "is_published", "invite_only")
        widgets = {"start_date": DateInput(), "end_date": DateInput()}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        builtin, self.fields = self.fields, {}
        self._layout, self._extra = [], []
        for fd in cf.active_fields():
            if fd.field_type == T.HEADING:
                self._layout.append((fd, None))
                continue
            if fd.key == "is_published" and self.instance.pk is None:
                continue                              # yangi kurs doim qoralama bo'lib boshlanadi (courses/manage.py)
            # matnli maydonning ruschasi ham bor: ustun (title_ru) yoki extra_data_ru
            for ending in ("", SUFFIX) if fd.key == "title" or fd.field_type in TEXT_TYPES else ("",):
                if fd.builtin:
                    name, field = fd.key + ending, self._builtin_field(fd, builtin[fd.key + ending], ending)
                else:
                    name, field = PREFIX + fd.key + ending, self._extra_field(fd, "extra_data" + ending)
                    self._extra.append((fd, name, "extra_data" + ending))
                self.fields[name] = field
                self._layout.append((fd, name))
        self.teacher_field = user is not None and user.is_platform_admin
        if self.teacher_field:
            staff = Q(role__in=[User.Role.TEACHER, User.Role.ADMIN], is_active=True, approval_status=User.Approval.APPROVED)
            self.fields["teacher"] = forms.ModelChoiceField(
                User.objects.filter(staff | Q(pk=self.instance.teacher_id)).order_by("last_name", "username"), required=False,
                label="Kurs o'qituvchisi", initial=self.instance.teacher_id or user.pk, help_text="Bu maydonni faqat administrator ko'radi.")
            self.fields["teacher"].label_from_instance = lambda u: f"{u.display_name} (@{u.username})"
        self.pair_languages()
        self.style_fields()

    # ----- maydonlarni yig'ish -----
    def _builtin_field(self, fd, field, ending):
        if fd.key == "description":
            if fd.field_type == T.RICHTEXT:
                field = RichTextFormField()
            else:
                field = PlainTextField(multiline=fd.field_type == T.TEXTAREA)
                self.initial["description" + ending] = html_to_plain(self.initial.get("description" + ending))
        field.label, field.help_text = word(fd.label), tr(fd.help_text)
        field.required = fd.key == "title" or (fd.required and fd.key not in cf.NEVER_REQUIRED)
        if fd.placeholder:
            field.widget.attrs["placeholder"] = tr(fd.placeholder)
        return field

    def _extra_field(self, fd, store):
        value = cf.to_initial((getattr(self.instance, store) or {}).get(fd.key), fd.field_type)
        if fd.field_type in cf.FILE_TYPES:
            field = ExtraFileField(image=fd.field_type == T.IMAGE, label=word(fd.label), required=fd.required, help_text=tr(fd.help_text))
            value = StoredFile(value) if value else None
        elif fd.field_type in (T.TEXT, T.TEXTAREA):
            field = PlainTextField(multiline=fd.field_type == T.TEXTAREA, label=word(fd.label), required=fd.required, help_text=tr(fd.help_text))
            if fd.placeholder:
                field.widget.attrs["placeholder"] = tr(fd.placeholder)
        else:
            field = build_field(fd)
        if fd.field_type in cf.CHOICE_TYPES and value:
            # admin variantni o'chirgan yoki nomini o'zgartirgan bo'lsa ham kursning tanlovi yo'qolmaydi
            known = {c for c, _ in field.choices}
            old = [v for v in (value if isinstance(value, list) else [value]) if v not in known]
            field.choices = [*field.choices, *((v, tr("{variant} (eski variant)", variant=v)) for v in old)]
        field.initial = value
        return field

    def layout(self):
        """Shablon uchun: bo'lim sarlavhalari va maydonlar admin belgilagan tartibda."""
        return [{"heading": fd, "field": None} if name is None else {"heading": None, "field": self[name], "half": fd.half_width} for fd, name in self._layout]

    # ----- tekshirish va saqlash -----
    def clean(self):
        data = super().clean()
        s, e = data.get("start_date", self.instance.start_date), data.get("end_date", self.instance.end_date)
        if s and e and e < s:
            raise ValidationError(get_text("course_msg.tugash_sanasi_boshlanish_sanasidan_oldin"))
        for name in ("description", "description_ru"):
            if self.instance.pk and name in data and name not in self.changed_data:
                data[name] = original(self.instance, name)     # muharrir turi almashgani eski formatni o'chirmasin
        return data

    def save(self, commit=True):
        course = super().save(commit=False)
        if self.teacher_field and self.cleaned_data.get("teacher"):
            course.teacher = self.cleaned_data["teacher"]
        stores = {store: dict(getattr(course, store) or {}) for store in ("extra_data", "extra_data_ru")}
        for fd, name, store in self._extra:
            extra = stores[store]
            if name not in self.changed_data:       # tegilmagan qiymat, jumladan boshqa turda saqlangani, joyida qoladi
                continue
            value = self.cleaned_data.get(name)
            if fd.field_type in cf.FILE_TYPES and value:
                extra[fd.key] = _store(value)
            elif value in (None, "", [], False) and fd.field_type != T.CHECKBOX:
                extra.pop(fd.key, None)
            else:
                extra[fd.key] = serialize(value)
        course.extra_data, course.extra_data_ru = stores.values()
        if commit:
            course.save()
        return course
