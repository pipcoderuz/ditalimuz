"""Test savollarini fayldan yuklash: fayl → ko'rib chiqish → tasdiqlash. Tasdiqlanmaguncha testga hech narsa qo'shilmaydi."""
import uuid

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Max
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from accounts.forms import StyledMixin
from accounts.permissions import teacher_required
from accounts.richtext import clean_html, excerpt
from design.texts import get_text, tr

from . import import_samples
from .importing import read_file, read_text
from .models import Choice, Question, Quiz
from .views import _manage_course


class QuestionImportForm(StyledMixin, forms.Form):
    file = forms.FileField(label="Fayl", required=False, widget=forms.FileInput(attrs={"accept": ".docx,.xlsx,.txt,.csv"}),
                           help_text="Word (.docx), Excel (.xlsx), .txt yoki .csv.")
    text = forms.CharField(label="Yoki savollarni shu yerga nusxalab qo'ying", required=False, strip=False,
                           widget=forms.Textarea(attrs={"rows": 8, "placeholder": "1. Savol matni\nA) birinchi variant\n*B) to'g'ri variant\nC) uchinchi variant"}))


def _quiz(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related("course"), pk=pk)
    _manage_course(request, quiz.course)
    return quiz


def _key(quiz):
    return f"quiz_import_{quiz.pk}"


def _store_image(content, ext):
    return default_storage.url(default_storage.save(f"uploads/rich/{uuid.uuid4().hex}{ext}", content))


def _fingerprint(html):
    """Bir xil savolni topish uchun: matn, kod va rasmlar bir xil bo'lsa — takror."""
    return " ".join(clean_html(html).split()).lower()


def _prepare(quiz, items):
    """Tozalash, kompetensiyani kurs ro'yxatidan topish va takrorlarni belgilash."""
    competencies = {c.name.strip().lower(): c.pk for c in quiz.course.competencies.all()}
    existing = {excerpt(q.body, 200).lower() for q in quiz.questions.all()}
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
            item["duplicate"] = tr("Matni shunday savol testda allaqachon bor.")
        elif mark in seen:
            item["duplicate"] = tr("Faylda takrorlangan: {qaysi} bilan bir xil.", qaysi=seen[mark])
        seen.setdefault(mark, item["where"])
    return items


@teacher_required
def question_import(request, pk):
    quiz = _quiz(request, pk)
    form = QuestionImportForm(request.POST, request.FILES) if request.method == "POST" else QuestionImportForm()
    if form.is_valid():
        f, text = form.cleaned_data["file"], form.cleaned_data["text"]
        try:
            if not f and not text.strip():
                raise ValidationError(get_text("quiz_msg.fayl_tanlang_yoki_savollarni_matn"))
            items = _prepare(quiz, read_file(f, _store_image) if f else read_text(text))
        except ValidationError as e:
            form.add_error("file" if f or not text.strip() else "text", e)
        else:
            request.session[_key(quiz)] = items
            return redirect("assessments:question_import_preview", pk=quiz.pk)
    return render(request, "assessments/question_import.html", {"form": form, "quiz": quiz, "course": quiz.course})


@teacher_required
def question_import_preview(request, pk):
    quiz = _quiz(request, pk)
    items = request.session.get(_key(quiz))
    if not items:
        messages.info(request, get_text("quiz_msg.avval_savollar_faylini_yuklang"))
        return redirect("assessments:question_import", pk=quiz.pk)
    if request.method == "POST":
        chosen = set(request.POST.getlist("pick"))
        picked = [x for i, x in enumerate(items) if str(i) in chosen and not x["errors"]]
        if picked:
            _create(quiz, picked)
            del request.session[_key(quiz)]
            messages.success(request, get_text("quiz_msg.ta_savol_testga_qoshildi", soni=len(picked)))
            return redirect(quiz)
        messages.error(request, get_text("quiz_msg.kamida_bitta_savolni_belgilang"))
    good = [x for x in items if not x["errors"]]
    return render(request, "assessments/question_import_preview.html", {
        "quiz": quiz, "course": quiz.course, "items": items, "good": len(good), "bad": len(items) - len(good),
        "picked": sum(1 for x in good if not x["duplicate"]),
    })


@transaction.atomic
def _create(quiz, items):
    order = quiz.questions.aggregate(m=Max("order"))["m"] or 0
    valid = set(quiz.course.competencies.values_list("pk", flat=True))     # ko'rib chiqish paytida o'chirilgan bo'lishi mumkin
    for order, item in enumerate(items, start=order + 1):
        several = sum(c["is_correct"] for c in item["choices"]) > 1
        q = Question.objects.create(
            quiz=quiz, text=item["text"], explanation=item["explanation"], points=item["points"], order=order,
            competency_id=item["competency_id"] if item["competency_id"] in valid else None,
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
