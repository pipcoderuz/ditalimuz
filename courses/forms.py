from django import forms
from django.core.exceptions import ValidationError

from accounts.forms import DateInput, StyledMixin
from accounts.richtext import RichTextFormField
from design.texts import get_text

from .models import Competency, CourseReview, Module, Topic, TopicFile


class ModuleForm(StyledMixin, forms.ModelForm):
    description = RichTextFormField(label="Tavsif", required=False, compact=True)

    class Meta:
        model = Module
        fields = ("title", "description", "start_date", "end_date")
        widgets = {"start_date": DateInput(), "end_date": DateInput()}

    def __init__(self, *args, course=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.course = course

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


class TopicForm(StyledMixin, forms.ModelForm):
    content = RichTextFormField(label="Mavzu matni", required=False)
    files = MultiFileField(label="Yuklab olinadigan fayllar", required=False, help_text="Bir nechta faylni birdan tanlash mumkin.")
    remove_files = forms.ModelMultipleChoiceField(label="Biriktirilgan fayllar", queryset=TopicFile.objects.none(), required=False,
                                                  widget=forms.CheckboxSelectMultiple, help_text="Olib tashlanadigan faylni belgilang.")

    class Meta:
        model = Topic
        fields = ("title", "content", "video_url", "video_file")

    field_order = ("title", "content", "remove_files", "files", "video_url", "video_file")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        attached = self.instance.files.all() if self.instance.pk else TopicFile.objects.none()
        if attached:
            self.fields["remove_files"].queryset = attached
        else:
            del self.fields["remove_files"]

    def save_files(self):
        """Mavzu saqlangandan keyin: belgilangan fayllar olinadi, yangilari qo'shiladi."""
        for old in self.cleaned_data.get("remove_files") or ():
            old.delete()
        for f in self.cleaned_data["files"]:
            TopicFile.objects.create(topic=self.instance, file=f)


class CompetencyForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Competency
        fields = ("name",)

    def __init__(self, *args, course, **kwargs):
        super().__init__(*args, **kwargs)
        self.course = course

    def clean_name(self):
        name = self.cleaned_data["name"]
        if self.course.competencies.filter(name=name).exclude(pk=self.instance.pk).exists():
            raise ValidationError(get_text("course_msg.bunday_kompetensiya_allaqachon_bor"))
        return name


class ReviewForm(forms.Form):
    rating = forms.IntegerField(min_value=1, max_value=5)
    comment = forms.CharField(required=False, max_length=CourseReview.MAX_COMMENT)
