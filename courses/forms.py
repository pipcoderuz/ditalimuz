from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from accounts.forms import DateInput, StyledMixin
from accounts.richtext import RichTextFormField
from design.bilingual import BilingualFormMixin
from design.texts import RU, UZ, get_text

from . import publishing
from .models import Competency, CourseReview, Module, Topic, TopicFile


class ModuleForm(BilingualFormMixin, StyledMixin, forms.ModelForm):
    description = RichTextFormField(label="Tavsif", required=False, compact=True)
    description_ru = RichTextFormField(label="Tavsif", required=False, compact=True)

    class Meta:
        model = Module
        fields = ("title", "title_ru", "description", "description_ru", "start_date", "end_date")
        widgets = {"start_date": DateInput(), "end_date": DateInput()}

    def __init__(self, *args, course=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.course = course
        self.pair_languages()

    def clean(self):
        data = super().clean()
        s, e, c = data.get("start_date"), data.get("end_date"), self.course
        if s and e and e < s:
            raise ValidationError(get_text("course_msg.modul_tugash_sanasi_boshlanish_sanasidan"))
        if c.start_date and ((s and s < c.start_date) or (e and e < c.start_date)):
            raise ValidationError(get_text("course_msg.modul_sanalari_kurs_boshlanishidan_oldin", sana=f"{c.start_date:%d.%m.%Y}"))
        if c.end_date and ((e and e > c.end_date) or (s and s > c.end_date)):
            raise ValidationError(get_text("course_msg.modul_sanalari_kurs_tugashidan_keyin", sana=f"{c.end_date:%d.%m.%Y}"))
        return data


class MultiFileInput(forms.FileInput):
    allow_multiple_selected = True


class MultiFileField(forms.FileField):
    widget = MultiFileInput

    def clean(self, data, initial=None):
        files = [f for f in (data or []) if f]
        if not files:
            return super().clean(None, initial) or []
        return [super(MultiFileField, self).clean(f, initial) for f in files]


class TopicForm(BilingualFormMixin, StyledMixin, forms.ModelForm):
    content = RichTextFormField(label="Mavzu matni", required=False)
    content_ru = RichTextFormField(label="Mavzu matni", required=False)
    files = MultiFileField(label="Yuklab olinadigan fayllar", required=False, help_text="Bir nechta faylni birdan tanlash mumkin.")
    files_ru = MultiFileField(label="Yuklab olinadigan fayllar", required=False,
                              help_text="Bittasi ham qo'shilmasa, ruscha o'qiyotganlarga o'zbekcha fayllar ko'rinadi.")
    remove_files = forms.ModelMultipleChoiceField(label="Biriktirilgan fayllar", queryset=TopicFile.objects.none(), required=False,
                                                  widget=forms.CheckboxSelectMultiple, help_text="Olib tashlanadigan faylni belgilang.")
    remove_files_ru = forms.ModelMultipleChoiceField(label="Biriktirilgan fayllar", queryset=TopicFile.objects.none(), required=False,
                                                     widget=forms.CheckboxSelectMultiple)

    DRAFT, NOW, LATER = "qoralama", "hozir", "vaqtida"
    opening = forms.ChoiceField(label="Talabalarga ochilishi", required=False, widget=forms.RadioSelect,
                                choices=[(DRAFT, "Qoralama: talabalar ko'rmaydi"), (NOW, "Hozir ochiq"), (LATER, "Belgilangan vaqtda ochilsin")])
    # Faqat «Belgilangan vaqtda» tanlanganda ko'rinadi (assets/src/input.css)
    opens_at = forms.DateTimeField(label="Ochilish vaqti", required=False, help_text="Toshkent vaqti bilan. Talabalarga xabar ham shu vaqtda boradi.",
                                   widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"))

    class Meta:
        model = Topic
        fields = ("title", "title_ru", "content", "content_ru", "video_url", "video_url_ru", "video_file", "video_file_ru")

    field_order = ("title", "content", "remove_files", "files", "video_url", "video_file", "opening", "opens_at")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pair_languages()
        for name, language in (("remove_files", UZ), ("remove_files_ru", RU)):
            attached = self.instance.files.filter(language=language) if self.instance.pk else TopicFile.objects.none()
            if attached:
                self.fields[name].queryset = attached
            else:
                del self.fields[name]
        topic = self.instance
        self.now_open = topic.is_open
        if topic.pk and topic.is_open and not publishing.can_hide(topic):        # talabalar o'qiyotgan mavzu yashirilmaydi
            del self.fields["opening"], self.fields["opens_at"]
        else:
            self.initial["opening"] = self.NOW if topic.is_open else self.DRAFT if topic.is_draft else self.LATER
            if self.initial["opening"] == self.LATER:
                self.initial["opens_at"] = timezone.localtime(topic.publish_at)

    def clean(self):
        data = super().clean()
        if data.get("opening") == self.LATER and "opens_at" not in self.errors:
            if not data.get("opens_at"):
                self.add_error("opens_at", get_text("draft.vaqt_kerak"))
            elif data["opens_at"] <= timezone.now():
                self.add_error("opens_at", get_text("draft.vaqt_otgan"))
        return data

    def save_opening(self):
        """Fayllar saqlangandan keyin chaqiriladi: ochiq qilingan mavzuning xabari tayyor darsga olib borsin. Tanlov yuborilmasa, o'zgarmaydi."""
        choice = self.cleaned_data.get("opening")
        if choice == self.NOW and not self.now_open:
            publishing.set_opening(self.instance, timezone.now())
        elif choice == self.LATER:
            publishing.set_opening(self.instance, self.cleaned_data["opens_at"])
        elif choice == self.DRAFT and not self.instance.is_draft:
            publishing.set_opening(self.instance, None)

    def save_files(self):
        """Mavzu saqlangandan keyin: belgilangan fayllar olinadi, yangilari qo'shiladi."""
        for name, language in (("files", UZ), ("files_ru", RU)):
            for old in self.cleaned_data.get(f"remove_{name}") or ():
                old.delete()
            for f in self.cleaned_data[name]:
                TopicFile.objects.create(topic=self.instance, file=f, language=language)


class CompetencyForm(BilingualFormMixin, StyledMixin, forms.ModelForm):
    class Meta:
        model = Competency
        fields = ("name", "name_ru")

    def __init__(self, *args, course, **kwargs):
        super().__init__(*args, **kwargs)
        self.course = course
        self.pair_languages()

    def clean_name(self):
        name = self.cleaned_data["name"]
        if self.course.competencies.filter(name=name).exclude(pk=self.instance.pk).exists():
            raise ValidationError(get_text("course_msg.bunday_kompetensiya_allaqachon_bor"))
        return name


class ReviewForm(forms.Form):
    rating = forms.IntegerField(min_value=1, max_value=5)
    comment = forms.CharField(required=False, max_length=CourseReview.MAX_COMMENT)
