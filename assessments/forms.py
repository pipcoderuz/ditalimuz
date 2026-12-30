import zipfile

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.forms import BaseInlineFormSet, inlineformset_factory

from accounts.forms import DateInput, StyledMixin, word_choices
from accounts.richtext import RichTextarea, RichTextFormField, html_to_plain
from courses.forms import MultiFileField
from courses.models import Topic
from design.bilingual import BilingualFormMixin, original
from design.texts import get_text, tr

from .github import parse_repo
from . import grading, sandbox
from .models import MAX_SCORE, AnswerFile, Assignment, Choice, CodeCheck, CodeTest, Difficulty, OpenQuestion, Question, Quiz, QuizDraw, RubricCriterion, Submission


class PassScoreMixin:
    """Maksimal ball so'ralmaydi — doim 100; o'tish bali undan oshmaydi."""

    def clean_pass_score(self):
        score = self.cleaned_data["pass_score"]
        if score is not None and score > MAX_SCORE:
            raise ValidationError(get_text("quiz_msg.otish_bali_maksimal_baldan_katta"))
        return score


MAX_ANSWER_FILES = 10


def check_files(files, kept=0):
    """Javobga biriktirilgan fayllar soni va hajmi."""
    if len(files) + kept > MAX_ANSWER_FILES:
        raise ValidationError(get_text("quiz_msg.javob_fayllar_soni", chegara=MAX_ANSWER_FILES))
    for f in files:
        if f.size > settings.MAX_ZIP_MB * 1024 * 1024:
            raise ValidationError(f"{f.name}: " + get_text("course_msg.fayl_hajmi_mb_dan_oshmasligi", chegara=settings.MAX_ZIP_MB))
    return files


class AnswerKeyMixin(forms.Form):
    """Topshiriq va savolga ixtiyoriy namunaviy javob: matn, kod, fayl. Talabaga hech qachon ko'rsatilmaydi."""

    answer_key = RichTextFormField(label="To'g'ri javob (faqat o'qituvchiga)", required=False, compact=True,
                                   help_text="Ixtiyoriy. Baholash paytida o'qituvchiga ko'rinadi, talabaga ko'rsatilmaydi.")
    key_files = MultiFileField(label="To'g'ri javob fayllari", required=False, help_text="Ixtiyoriy. Bir nechta faylni birdan tanlash mumkin.")
    remove_key_files = forms.ModelMultipleChoiceField(label="Biriktirilgan javob fayllari", queryset=AnswerFile.objects.none(), required=False,
                                                      widget=forms.CheckboxSelectMultiple, help_text="Olib tashlanadigan faylni belgilang.")

    def setup_key(self, after):
        """Javob maydonlarini shart matnidan keyin qo'yadi."""
        attached = self.instance.key_files.all() if self.instance.pk else AnswerFile.objects.none()
        if attached:
            self.fields["remove_key_files"].queryset = attached
        else:
            del self.fields["remove_key_files"]
        mine = [n for n in ("answer_key", "remove_key_files", "key_files") if n in self.fields]
        rest = [n for n in self.fields if n not in mine]
        at = rest.index(after) + 1
        self.order_fields([*rest[:at], *mine, *rest[at:]])

    def clean_key_files(self):
        removed = self.cleaned_data.get("remove_key_files") or ()
        old = self.instance.key_files.count() if self.instance.pk else 0
        return check_files(self.cleaned_data["key_files"], old - len(removed))

    def save_key_files(self):
        """Topshiriq yoki savol saqlangandan keyin chaqiriladi."""
        for old in self.cleaned_data.get("remove_key_files") or ():
            old.delete()
        for f in self.cleaned_data["key_files"]:
            self.instance.key_files.create(file=f, name=f.name[-255:], size=f.size)


class QuizForm(BilingualFormMixin, PassScoreMixin, StyledMixin, forms.ModelForm):
    """Test turi (kirish / mavzu / modul / yakuniy) va qaysi mavzu/modulga tegishli ekani yaratilayotganda belgilanadi."""

    description = RichTextFormField(label="Tavsif", required=False)
    description_ru = RichTextFormField(label="Tavsif", required=False)

    class Meta:
        model = Quiz
        fields = ("title", "title_ru", "description", "description_ru", "pass_score", "max_attempts", "time_limit_minutes", "shuffle_questions", "shuffle_choices", "required", "order")

    def __init__(self, *args, course, kind=None, module=None, topic=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.course = course
        self.kind = self.instance.kind if self.instance.pk else kind
        self.module = self.instance.module if self.instance.pk else module
        self.topic = self.instance.topic if self.instance.pk else topic
        self.fields["order"].required = False
        if self.kind in (Quiz.Kind.PRETEST, Quiz.Kind.FINAL):
            del self.fields["required"], self.fields["order"]
        if self.kind == Quiz.Kind.PRETEST:
            del self.fields["max_attempts"]
        self.pair_languages()
        self.style_fields()

    def clean(self):
        data = super().clean()
        if self.kind in (Quiz.Kind.PRETEST, Quiz.Kind.FINAL):
            others = self.course.quizzes.filter(kind=self.kind).exclude(pk=self.instance.pk)
            if others.exists():
                raise ValidationError(get_text("quiz_msg.bu_kursda_bunday_test_allaqachon"))
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.course, obj.kind, obj.module, obj.topic = self.course, self.kind, self.module, self.topic
        if self.kind == Quiz.Kind.PRETEST:
            obj.max_attempts = 1
        if self.kind in (Quiz.Kind.PRETEST, Quiz.Kind.FINAL):
            obj.required = True
        if commit:
            obj.save()
        return obj


def course_topics(course):
    return Topic.objects.filter(module__course=course).order_by("module__order", "module_id", "order", "id")


class DrawForm(StyledMixin, forms.ModelForm):
    """Testga bankdan tasodifiy savollar qoidasi. Bo'sh qoldirilgan shart — farqi yo'q."""

    class Meta:
        model = QuizDraw
        fields = ("count", "topic", "competency", "difficulty")

    def __init__(self, *args, course, quiz, **kwargs):
        super().__init__(*args, initial={"topic": quiz.topic_id}, **kwargs)
        self.fields["topic"].queryset, self.fields["competency"].queryset = course_topics(course), course.competencies.all()
        for name, label in (("topic", "Hamma mavzular"), ("competency", "Hamma kompetensiyalar")):
            self.fields[name].empty_label = tr(label)
        self.fields["difficulty"].choices = [("", tr("Har qanday qiyinlikda")), *word_choices(Difficulty.choices)]


class QuestionForm(BilingualFormMixin, StyledMixin, forms.ModelForm):
    """Savol matni, kodi va rasmi bitta muharrirda yoziladi (`text`)."""

    text = RichTextFormField(label="Savol", help_text="Matn, kod va rasmni shu yerning o'zida yozing. Rasmni nusxalab qo'yish yoki sudrab tashlash ham mumkin.")
    text_ru = RichTextFormField(label="Savol", required=False)
    explanation = RichTextFormField(label="Tushuntirish", required=False, compact=True, help_text="Talabaga to'g'ri javoblar ochilganda ko'rinadi.")
    explanation_ru = RichTextFormField(label="Tushuntirish", required=False, compact=True)

    class Meta:
        model = Question
        fields = ("text", "text_ru", "kind", "case_sensitive", "points", "topic", "competency", "difficulty", "is_bug_hunt", "explanation", "explanation_ru")

    def __init__(self, *args, course=None, in_bank=False, **kwargs):
        super().__init__(*args, **kwargs)
        if in_bank:
            self.fields["topic"].queryset = course_topics(course)
        else:                               # mavzu va qiyinlik bankdan tanlash uchun kerak
            del self.fields["topic"], self.fields["difficulty"]
        self.fields["competency"].queryset = course.competencies.all()
        self.fields["competency"].required = False
        if self.instance.pk:
            self.initial["text"] = original(self.instance, "body")   # eski savolning alohida kodi ham muharrirga tushadi
        self.pair_languages()
        self.style_fields()

    def save(self, commit=True):
        self.instance.code_snippet = ""   # kod endi matnning ichida
        self.instance.case_sensitive = self.instance.case_sensitive and self.instance.kind == Question.Kind.SHORT
        return super().save(commit)


class ChoiceForm(BilingualFormMixin, StyledMixin, forms.ModelForm):
    """Bitta qator. Savol turiga qarab `text` (formatlangan) yoki `plain` (yoziladigan javob, oddiy matn) ishlatiladi, juftlashda `match` ham."""

    text = RichTextFormField(label="Variant", compact=True, required=False)
    text_ru = RichTextFormField(label="Variant", compact=True, required=False)
    plain = forms.CharField(label="Qabul qilinadigan javob", required=False, strip=False, max_length=grading.MAX_OUTPUT,
                            widget=forms.Textarea(attrs={"rows": 1, "spellcheck": "false", "autocapitalize": "off"}))
    order = forms.IntegerField(required=False, min_value=0, max_value=1000, widget=forms.HiddenInput)

    class Meta:
        model = Choice
        fields = ("text", "text_ru", "match", "match_ru", "is_correct", "order")

    def __init__(self, *args, kind="", **kwargs):
        super().__init__(*args, **kwargs)
        self.kind = kind
        self.fields["plain"].widget.attrs["class"] = "input font-mono"
        if self.instance.pk and self.instance.question.kind in Question.WRITE:
            self.initial.update(plain=original(self.instance, "text"), text="")
        self.pair_languages()

    def clean(self):
        data = super().clean()
        data["order"] = data.get("order") or 0
        for name in ("match", "match_ru"):
            data[name] = " ".join((data.get(name) or "").split()) if self.kind == Question.Kind.MATCH else ""
        if self.kind in Question.WRITE:
            data["text_ru"] = ""                # har tildagi javob alohida qatorga yoziladi: hammasi to'g'ri hisoblanadi
            data["text"] = (data.get("plain") or "").replace("\r\n", "\n")
            if not data["text"].strip():
                data["text"] = ""
            elif self.kind == Question.Kind.SHORT:
                data["text"] = " ".join(data["text"].split())
                if len(data["text"]) > grading.MAX_SHORT:
                    self.add_error("plain", tr("Qisqa javob {soni} belgidan oshmasin.", soni=grading.MAX_SHORT))
        if self.kind not in Question.CHOOSE:
            data["is_correct"] = True           # bu turlarda har qator to'g'ri javobning qismi
        if self.kind == Question.Kind.MATCH and bool(data.get("text")) != bool(data["match"]):
            self.add_error("match", tr("Juftlikning ikkala tomonini to'ldiring."))
        if data.get("text_ru") and not data.get("text"):
            self.add_error("text", tr("Avval o'zbekchasini yozing."))
        return data

    @property
    def blank(self):
        """Hech narsa yozilmagan qator saqlanmaydi, avval saqlangan bo'lsa o'chiriladi."""
        data = getattr(self, "cleaned_data", {})
        return not self.errors and not data.get("text") and not data.get("match")


class BaseChoiceFormSet(BaseInlineFormSet):
    def __init__(self, *args, kind="", **kwargs):
        self.kind = kind
        super().__init__(*args, **kwargs)
        self.extra = 0 if self.instance.pk else 4   # qolgani «+ Variant» tugmasi bilan qo'shiladi

    def get_form_kwargs(self, index):
        return {**super().get_form_kwargs(index), "kind": self.kind}

    def _should_delete_form(self, form):
        return super()._should_delete_form(form) or form.blank

    def alive_forms(self):
        return [f for f in self.forms if f.cleaned_data and not self._should_delete_form(f)]

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        alive, kinds = [f.cleaned_data for f in self.alive_forms()], Question.Kind
        if self.kind in Question.WRITE:
            if not alive:
                raise ValidationError(tr("Kamida bitta to'g'ri javobni yozing."))
        elif self.kind == kinds.MATCH:
            if len({d["match"] for d in alive}) < 2:
                raise ValidationError(tr("Kamida 2 ta har xil juft yozing."))
        elif self.kind == kinds.ORDER:
            if len({d["text"] for d in alive}) < 2:
                raise ValidationError(tr("Kamida 2 ta har xil qator yozing."))
        elif len(alive) < 2:
            raise ValidationError(get_text("quiz_msg.kamida_2_ta_javob_varianti"))
        elif not any(d.get("is_correct") for d in alive):
            raise ValidationError(get_text("quiz_msg.kamida_bitta_togri_javobni_belgilang"))

        # O'zbekchasi har xil ikki qatorning ruschasi bir xil bo'lsa, ruscha o'qiyotgan talaba ularni ajrata olmaydi
        if side := {kinds.MATCH: "match", kinds.ORDER: "text"}.get(self.kind):
            if len({d.get(f"{side}_ru") or d[side] for d in alive}) < len({d[side] for d in alive}):
                raise ValidationError(tr("O'zbekchasi har xil bo'lgan ikki qatorning ruschasi bir xil yozilgan."))

    def correct_count(self):
        return sum(1 for f in self.alive_forms() if f.cleaned_data.get("is_correct"))


ChoiceFormSet = inlineformset_factory(Question, Choice, form=ChoiceForm, formset=BaseChoiceFormSet, extra=4, can_delete=True)


class AssignmentForm(BilingualFormMixin, AnswerKeyMixin, PassScoreMixin, StyledMixin, forms.ModelForm):
    description = RichTextFormField(label="Topshiriq sharti")
    description_ru = RichTextFormField(label="Topshiriq sharti", required=False)

    class Meta:
        model = Assignment
        fields = ("title", "title_ru", "description", "description_ru", "answer_key", "pass_score", "due_amount", "due_unit", "due_date", "required", "check_plagiarism")
        widgets = {"due_date": DateInput(), "due_unit": forms.RadioSelect()}

    def __init__(self, *args, kind=None, **kwargs):
        super().__init__(*args, **kwargs)
        kind = self.instance.kind if self.instance.pk else kind
        if kind == Assignment.Kind.FINAL:
            del self.fields["required"]
        self.fields["due_date"].help_text = get_text("quiz_msg.ixtiyoriy_bosh_qoldirilsa_muddat_modul")
        if kind == Assignment.Kind.TOPIC:
            self.fields["due_amount"].help_text = get_text("quiz_msg.muddat_mavzu_ochilgandan")
            self.fields["due_amount"].unit = self["due_unit"]       # son va birligi bitta maydon bo'lib chiqadi (partials/field.html)
            self.fields["due_unit"].shown_in_pair = True
            if self.instance.due_date:           # avval sana bilan qo'yilgan muddat ko'rinib tursin va olib tashlansin
                self.fields["due_date"].help_text = get_text("quiz_msg.muddat_eski_sana")
            else:
                del self.fields["due_date"]
        else:
            del self.fields["due_amount"], self.fields["due_unit"]
        self.setup_key("description")
        self.pair_languages()
        self.style_fields()


    def clean(self):
        data = super().clean()
        if data.get("due_amount"):
            data["due_date"] = None              # ikkita muddat bir vaqtda turmaydi
        return data


class CriterionForm(BilingualFormMixin, StyledMixin, forms.ModelForm):
    class Meta:
        model = RubricCriterion
        fields = ("name", "name_ru", "description", "description_ru", "max_score")
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Mezon nomi"}),
            "description": forms.TextInput(attrs={"placeholder": "Izoh (ixtiyoriy)"}),
            "max_score": forms.NumberInput(attrs={"placeholder": "Ball"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pair_languages()


class BaseCriteriaFormSet(BaseInlineFormSet):
    def total(self):
        return sum(
            f.cleaned_data["max_score"] for f in self.forms
            if f.cleaned_data and not f.cleaned_data.get("DELETE") and f.cleaned_data.get("max_score")
        )

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        if self.total() <= 0:
            raise ValidationError(get_text("quiz_msg.rubrikada_kamida_bitta_mezon_ball"))
        if self.total() != MAX_SCORE:
            raise ValidationError(get_text("quiz_msg.rubrika_yigindisi_100", ball=self.total()))


CriteriaFormSet = inlineformset_factory(Assignment, RubricCriterion, form=CriterionForm, formset=BaseCriteriaFormSet, extra=1, can_delete=True)


class CodeCheckForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = CodeCheck
        fields = ("enabled", "language", "time_limit", "auto_publish")
        help_texts = {"auto_publish": "O'chirilsa, tizim bahoni faqat taklif qiladi, o'qituvchi bir bosishda tasdiqlaydi."}


class CodeTestForm(StyledMixin, forms.ModelForm):
    # strip=False: boshidagi bo'shliq va bo'sh qatorlar ham ma'lumotning qismi
    stdin = forms.CharField(label="Kiritiladigan ma'lumot", required=False, strip=False, max_length=20_000, widget=forms.Textarea(attrs={"rows": 3}))
    code = forms.CharField(label="Qo'shimcha kod", required=False, strip=False, max_length=5_000, widget=forms.Textarea(attrs={"rows": 2}))
    expected = forms.CharField(label="Kutilgan natija", strip=False, max_length=20_000, widget=forms.Textarea(attrs={"rows": 3}))

    class Meta:
        model = CodeTest
        fields = ("stdin", "code", "expected", "weight", "is_open")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("stdin", "code", "expected"):
            self.fields[name].widget.attrs.update({"class": "input font-mono", "spellcheck": "false"})

    def has_changed(self):
        """Bo'sh yangi qator (yoki sahifada olib tashlangani) hisobga olinmaydi, vazn standart qiymatda tursa ham."""
        if self.instance.pk:
            return super().has_changed()
        return any((self.data.get(self.add_prefix(name)) or "").strip() for name in ("stdin", "code", "expected"))

    def clean(self):
        data = super().clean()
        for name in ("stdin", "code", "expected"):
            data[name] = (data.get(name) or "").replace("\r\n", "\n")          # brauzer \r\n yuboradi, dasturga \n kerak
        return data


class BaseCodeTestFormSet(BaseInlineFormSet):
    language = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.extra = 0 if self.instance.pk else 1

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        alive = [f.cleaned_data for f in self.forms if f.cleaned_data and not f.cleaned_data.get("DELETE")]
        if not alive:
            raise ValidationError(tr("Kamida bitta test qo'shing."))
        lang = sandbox.LANGUAGES.get(self.language)
        if lang and not lang.extra_code and any(d.get("code", "").strip() for d in alive):
            raise ValidationError(tr("Qo'shimcha kod faqat Python va JavaScript uchun ishlaydi."))


CodeTestFormSet = inlineformset_factory(CodeCheck, CodeTest, form=CodeTestForm, formset=BaseCodeTestFormSet, extra=1,
                                        max_num=30, validate_max=True, can_delete=True)


class SubmissionForm(StyledMixin, forms.ModelForm):
    comment = RichTextFormField(label="Izoh", required=False, compact=True)

    class Meta:
        model = Submission
        fields = ("method", "zip_file", "github_url", "comment")
        widgets = {
            "method": forms.RadioSelect,
            "github_url": forms.URLInput(attrs={"placeholder": "https://github.com/foydalanuvchi/repozitoriy"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["method"].choices = [c for c in self.fields["method"].choices if c[0] in (Submission.Method.ZIP, Submission.Method.GITHUB)]

    def clean(self):
        data = super().clean()
        method = data.get("method")
        if method == Submission.Method.ZIP:
            f = data.get("zip_file")
            if not f:
                self.add_error("zip_file", get_text("quiz_msg.zip_faylni_yuklang"))
            elif f.size > settings.MAX_ZIP_MB * 1024 * 1024:
                self.add_error("zip_file", get_text("course_msg.fayl_hajmi_mb_dan_oshmasligi", chegara=settings.MAX_ZIP_MB))
            elif not zipfile.is_zipfile(f):
                self.add_error("zip_file", get_text("quiz_msg.bu_zip_arxiv_emas"))
            else:
                f.seek(0)
            data["github_url"] = ""
        elif method == Submission.Method.GITHUB:
            url = data.get("github_url", "")
            if not url or not parse_repo(url):
                self.add_error("github_url", get_text("quiz_msg.togri_github_repozitori_havolasini_kiriting"))
            data["zip_file"] = None
        return data


class GradeForm(StyledMixin, forms.Form):
    teacher_comment = RichTextFormField(label="Umumiy xulosa", required=False, compact=True)

    def __init__(self, *args, criteria=(), initial_scores=None, **kwargs):
        super().__init__(*args, **kwargs)
        initial_scores = initial_scores or {}
        self.criteria = list(criteria)
        comment_field = self.fields.pop("teacher_comment")
        for c in self.criteria:
            score, note = initial_scores.get(c.pk, (0, ""))
            self.fields[f"s_{c.pk}"] = forms.IntegerField(
                label=f"{c.name} (0–{c.max_score})", min_value=0, max_value=c.max_score, initial=score, help_text=c.description
            )
            self.fields[f"n_{c.pk}"] = forms.CharField(label=tr("{mezon}: izoh", mezon=c.name), required=False, initial=note, max_length=300)
        self.fields["teacher_comment"] = comment_field
        self.style_fields()

    def scores(self):
        return [(c, self.cleaned_data[f"s_{c.pk}"], self.cleaned_data.get(f"n_{c.pk}", "")) for c in self.criteria]


class ReviewCommentForm(StyledMixin, forms.Form):
    file_path = forms.CharField(label="Fayl", max_length=300)
    line_start = forms.IntegerField(label="Qator (dan)", min_value=1)
    line_end = forms.IntegerField(label="Qator (gacha)", min_value=1, required=False)
    text = forms.CharField(label="Izoh", widget=forms.Textarea(attrs={"rows": 2}))

    def clean(self):
        data = super().clean()
        s, e = data.get("line_start"), data.get("line_end")
        if s and e and e < s:
            self.add_error("line_end", get_text("quiz_msg.oxirgi_qator_boshlanish_qatoridan_kichik"))
        return data


class OpenQuestionForm(BilingualFormMixin, AnswerKeyMixin, PassScoreMixin, StyledMixin, forms.ModelForm):
    text = RichTextFormField(label="Savol")
    text_ru = RichTextFormField(label="Savol", required=False)

    class Meta:
        model = OpenQuestion
        fields = ("text", "text_ru", "answer_key", "pass_score", "required", "order", "check_plagiarism")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["order"].required = False
        self.setup_key("text")
        self.pair_languages()
        self.style_fields()


class AnswerForm(StyledMixin, forms.Form):
    """Talabaning baholanadigan javobi (assessments/answers.py): matn, kod va fayllar — kamida bittasi. kept — joyida qoladigan fayllar soni."""

    text = RichTextFormField(label="Javobingiz", required=False,
                             widget=RichTextarea(attrs={"placeholder": "Javob yoki kod yozing…", "data-paste": "code"}, compact=True))
    files = MultiFileField(label="Fayllar", required=False)

    def __init__(self, *args, kept=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.kept = kept

    def clean_files(self):
        return check_files(self.cleaned_data["files"], self.kept)

    def clean(self):
        data = super().clean()
        text = data.get("text", "")
        if not self.errors and not (data["files"] or self.kept or html_to_plain(text).strip() or "<img" in text):
            raise ValidationError(get_text("quiz_msg.javob_bosh_bolishi_mumkin_emas"))
        return data


class OpenGradeForm(StyledMixin, forms.Form):
    score = forms.IntegerField(label="Ball", min_value=0)
    feedback = RichTextFormField(label="Izoh", required=False, widget=RichTextarea(attrs={"placeholder": "Talabaga izoh…"}, compact=True))

    def __init__(self, *args, question, **kwargs):
        super().__init__(*args, **kwargs)
        self.question = question
        self.fields["score"].max_value = question.max_score
        self.fields["score"].label = get_text("quiz_msg.ball_0", maksimal=question.max_score)
        self.style_fields()

    def clean_score(self):
        score = self.cleaned_data["score"]
        if score > self.question.max_score:
            raise ValidationError(get_text("quiz_msg.ball_dan_oshmasligi_kerak", maksimal=self.question.max_score))
        return score
