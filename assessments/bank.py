"""Kurs savollar banki: savollarni mavzu, kompetensiya va qiyinlik bo'yicha saqlash, testga nusxalash va tasodifiy tanlash."""
import random

from django.db import transaction
from django.db.models import Max

from accounts.richtext import clean_html
from design.bilingual import originals

from .models import AttemptAnswer, Question


def questions(course):
    return Question.objects.filter(bank=course, archived=False)


def matching(rule):
    """Qoidaga (QuizDraw) mos bank savollari."""
    where = {name: value for name in ("topic_id", "competency_id", "difficulty") if (value := getattr(rule, name))}
    return questions(rule.quiz.course).filter(**where)


def draw(quiz, student=None):
    """Test qoidalari bo'yicha tasodifiy savollar: takrorsiz, avval shu talabaga bu testda tushmaganlari.

    Tanlovi eng tor qoida birinchi oladi, aks holda keng qoida uning savollarini olib qo'yishi mumkin."""
    rules = [(rule, set(matching(rule).values_list("pk", flat=True))) for rule in quiz.draws.select_related("quiz__course")]
    if not rules:
        return []
    seen = set(AttemptAnswer.objects.filter(attempt__quiz=quiz, attempt__student=student).values_list("question", flat=True)) if student else set()
    taken = []
    for rule, pool in sorted(rules, key=lambda x: len(x[1])):
        pool = list(pool.difference(taken))
        random.shuffle(pool)
        taken += sorted(pool, key=lambda pk: pk in seen)[:rule.count]
    found = Question.objects.prefetch_related("choices").in_bulk(taken)
    picked = [found[pk] for pk in taken if pk in found]
    random.shuffle(picked)
    return picked


def summary(quiz):
    """Test sahifasi uchun: qoidalar, har biriga mos savollar soni va talabaga jami nechta savol tushishi."""
    rules = list(quiz.draws.select_related("quiz__course", "topic", "competency"))
    for rule in rules:
        rule.available = matching(rule).count()
    drawn = len(draw(quiz)) if rules else 0
    return {"rules": rules, "drawn": drawn, "short": drawn < sum(r.count for r in rules)}


def has_questions(quiz):
    return quiz.questions.exists() or any(matching(rule).exists() for rule in quiz.draws.select_related("quiz__course"))


@originals()
def fingerprint(question):
    """Bir xil savolni topish uchun: matn, kod, rasm va variantlar bir xil bo'lsa — takror."""
    rows = list(question.choices.all())
    if question.kind in question.CHOOSE:
        return " ".join(clean_html(question.body + "".join(c.text for c in rows)).split()).lower()
    return (question.kind, question.case_sensitive, " ".join(clean_html(question.body).split()).lower(), *((c.text, c.match) for c in rows))


@transaction.atomic
@originals()
def copy(found, *, quiz=None, bank=None, **changes):
    """Savollar nusxasini testga yoki bankka qo'shadi, u yerda bori qayta qo'shilmaydi. Qaytaradi: (qo'shilgani, takrori)."""
    home = quiz.questions.all() if quiz else questions(bank)
    known = {fingerprint(q) for q in home.prefetch_related("choices")}
    order, added, skipped = home.aggregate(m=Max("order"))["m"] or 0, 0, 0
    for q in found:
        mark = fingerprint(q)
        if mark in known:
            skipped += 1
            continue
        known.add(mark)
        order, added = order + 1, added + 1
        values = {f.attname: getattr(q, f.attname) for f in q._meta.concrete_fields if not f.primary_key}
        new = Question.objects.create(**{**values, "quiz_id": quiz and quiz.pk, "bank_id": bank and bank.pk, "order": order, "archived": False, **changes})
        for c in q.choices.all():
            new.choices.create(text=c.text, text_ru=c.text_ru, match=c.match, match_ru=c.match_ru, is_correct=c.is_correct, order=c.order)
    return added, skipped


def remove(found):
    """Bankdan o'chirish. Talaba javob bergan savol yashiriladi: natija sahifalari va statistika buzilmasin."""
    n = 0
    for q in found:
        n += 1
        if q.answers.exists():
            q.archived = True
            q.save(update_fields=["archived"])
        else:
            q.delete()
    return n
