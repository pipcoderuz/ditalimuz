"""Savollarni testga yoki kurs bankiga fayldan yuklash: fayl → ko'rib chiqish → tasdiqlash. Tasdiqlanmaguncha hech narsa qo'shilmaydi."""
import uuid
from functools import wraps

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Max
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.forms import StyledMixin
from accounts.permissions import teacher_required
from accounts.richtext import clean_html, excerpt
from courses.models import Course, Topic
from design.bilingual import both, originals
from design.texts import get_text, tr

from . import bank, import_samples
from .forms import course_topics
from .importing import read_file, read_text
from .models import Choice, Difficulty, Question, Quiz
from .views import _manage_course


class QuestionImportForm(StyledMixin, forms.Form):
    file = forms.FileField(label="Fayl", required=False, widget=forms.FileInput(attrs={"accept": ".docx,.xlsx,.txt,.csv"}),
                           help_text="Word (.docx), Excel (.xlsx), .txt yoki .csv.")
    text = forms.CharField(label="Yoki savollarni shu yerga nusxalab qo'ying", required=False, strip=False,
                           widget=forms.Textarea(attrs={"rows": 8, "placeholder": "1. Savol matni\nA) birinchi variant\n*B) to'g'ri variant\nC) uchinchi variant"}))


class BankImportForm(QuestionImportForm):
    """Bankda faylning hamma savoliga birdan mavzu va qiyinlik beriladi."""

    topic = forms.ModelChoiceField(label="Mavzu", queryset=Topic.objects.none(), required=False)
    difficulty = forms.ChoiceField(label="Qiyinligi", choices=Difficulty.choices, initial=Difficulty.MEDIUM)
    field_order = ("topic", "difficulty", "file", "text")

    def __init__(self, *args, course, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["topic"].queryset = course_topics(course)


class Home:
    """Savollar qayerga yuklanadi: testga (quiz) yoki kurs bankiga."""

    def __init__(self, course, quiz=None):
        self.course, self.quiz = course, quiz
        self.key = f"quiz_import_{quiz.pk}" if quiz else f"bank_import_{course.pk}"
        self.title = quiz.title if quiz else tr("Savollar banki")
        self.url = quiz.get_absolute_url() if quiz else reverse("assessments:bank", args=[course.slug])
        self.import_url = reverse("assessments:question_import", args=[quiz.pk]) if quiz else reverse("assessments:bank_import", args=[course.slug])
        self.preview_url = f"{self.import_url}korish/"

    @property
    def questions(self):
        return self.quiz.questions.all() if self.quiz else bank.questions(self.course)


def quiz_home(view):
    @wraps(view)
    def wrapper(request, pk):
        quiz = get_object_or_404(Quiz.objects.select_related("course"), pk=pk)
        return view(request, Home(_manage_course(request, quiz.course), quiz))
    return teacher_required(wrapper)


def bank_home(view):
    @wraps(view)
    def wrapper(request, slug):
        return view(request, Home(_manage_course(request, get_object_or_404(Course, slug=slug))))
    return teacher_required(wrapper)


def _store_image(content, ext):
    return default_storage.url(default_storage.save(f"uploads/rich/{uuid.uuid4().hex}{ext}", content))


def _fingerprint(html):
    """Bir xil savolni topish uchun: matn, kod va rasmlar bir xil bo'lsa — takror."""
    return " ".join(clean_html(html).split()).lower()


@originals()
def _prepare(home, items):
    """Tozalash, kompetensiyani kurs ro'yxatidan topish va takrorlarni belgilash."""
    competencies = {name.strip().lower(): c.pk for c in home.course.competencies.all() for name in both(c, "name")}
    existing = {excerpt(q.body, 200).lower() for q in home.questions}
    seen = {}
    for item in items:
        for key in ("text", "explanation"):
            item[key] = clean_html(item[key])
        for choice in item["choices"]:
            choice["text"] = clean_html(choice["text"])
        name = item["competency"]
        item["competency_id"] = competencies.get(name.lower()) if name else None
        if name and not item["competency_id"]:
            item["warnings"].append(tr("«{nomi}» kompetensiyasi kursda yo'q, savol kompetensiyasiz qo'shiladi.", nomi=name))
        mark = _fingerprint(item["text"] + "".join(c["text"] for c in item["choices"]))
        item["duplicate"] = ""
        plain = excerpt(item["text"], 200).lower()
        if plain != "[rasm]" and plain in existing:
            item["duplicate"] = tr("Matni shunday savol testda allaqachon bor.") if home.quiz else tr("Matni shunday savol bankda allaqachon bor.")
        elif mark in seen:
            item["duplicate"] = tr("Faylda takrorlangan: {qaysi} bilan bir xil.", qaysi=seen[mark])
        seen.setdefault(mark, item["where"])
    return items


def _import(request, home):
    data = (request.POST, request.FILES) if request.method == "POST" else ()
    form = QuestionImportForm(*data) if home.quiz else BankImportForm(*data, course=home.course)
    if form.is_valid():
        f, text = form.cleaned_data["file"], form.cleaned_data["text"]
        try:
            if not f and not text.strip():
                raise ValidationError(get_text("quiz_msg.fayl_tanlang_yoki_savollarni_matn"))
            items = _prepare(home, read_file(f, _store_image) if f else read_text(text))
        except ValidationError as e:
            form.add_error("file" if f or not text.strip() else "text", e)
        else:
            if not home.quiz:
                topic = form.cleaned_data["topic"]
                for item in items:
                    item.update(topic_id=topic and topic.pk, difficulty=form.cleaned_data["difficulty"])
            request.session[home.key] = items
            return redirect(home.preview_url)
    return render(request, "assessments/question_import.html", {"form": form, "home": home, "course": home.course})


def _preview(request, home):
    items = request.session.get(home.key)
    if not items:
        messages.info(request, get_text("quiz_msg.avval_savollar_faylini_yuklang"))
        return redirect(home.import_url)
    if request.method == "POST":
        chosen = set(request.POST.getlist("pick"))
        picked = [x for i, x in enumerate(items) if str(i) in chosen and not x["errors"]]
        if picked:
            _create(home, picked)
            del request.session[home.key]
            messages.success(request, get_text("quiz_msg.ta_savol_testga_qoshildi", soni=len(picked)) if home.quiz
                             else tr("Bankka {soni} ta savol qo'shildi.", soni=len(picked)))
            return redirect(home.url)
        messages.error(request, get_text("quiz_msg.kamida_bitta_savolni_belgilang"))
    good = [x for x in items if not x["errors"]]
    return render(request, "assessments/question_import_preview.html", {
        "home": home, "course": home.course, "items": items, "good": len(good), "bad": len(items) - len(good),
        "picked": sum(1 for x in good if not x["duplicate"]),
    })


question_import, question_import_preview = quiz_home(_import), quiz_home(_preview)
bank_import, bank_import_preview = bank_home(_import), bank_home(_preview)


@transaction.atomic
def _create(home, items):
    order = home.questions.aggregate(m=Max("order"))["m"] or 0
    valid = set(home.course.competencies.values_list("pk", flat=True))     # ko'rib chiqish paytida o'chirilgan bo'lishi mumkin
    topics = set(course_topics(home.course).values_list("pk", flat=True))
    for order, item in enumerate(items, start=order + 1):
        several = sum(c["is_correct"] for c in item["choices"]) > 1
        q = Question.objects.create(
            quiz=home.quiz, bank=None if home.quiz else home.course, text=item["text"], explanation=item["explanation"], points=item["points"], order=order,
            competency_id=item["competency_id"] if item["competency_id"] in valid else None,
            topic_id=item.get("topic_id") if item.get("topic_id") in topics else None, difficulty=item.get("difficulty", Difficulty.MEDIUM),
            kind=Question.Kind.MULTIPLE if several else Question.Kind.SINGLE)
        for c in item["choices"]:                       # bittalab: tartib id bo'yicha
            Choice.objects.create(question=q, text=c["text"], is_correct=c["is_correct"])


@teacher_required
def question_import_sample(request, ext):
    if ext not in import_samples.SAMPLES:
        raise Http404
    build, content_type = import_samples.SAMPLES[ext]
    response = HttpResponse(build(), content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="test-namuna.{ext}"'
    return response
