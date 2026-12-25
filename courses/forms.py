from django import forms
from django.core.exceptions import ValidationError

from accounts.forms import DateInput, StyledMixin
from accounts.richtext import RichTextFormField
from design.texts import get_text

from .models import Competency, Module, Topic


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


class TopicForm(StyledMixin, forms.ModelForm):
    content = RichTextFormField(label="Mavzu matni", required=False)

    class Meta:
        model = Topic
        fields = ("title", "content", "attachment", "video_url", "video_file")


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
