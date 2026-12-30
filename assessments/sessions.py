"""Test topshirish jarayoni: boshlangan test serverda turadi.

  * Boshlash — QuizSession yaratiladi: savollar tanlanadi (bankdan ham), aralashtiriladi va tugash payti belgilanadi.
  * Belgilangan har bir javob darhol saqlanadi, sahifa yangilansa yoki internet uzilsa test to'xtagan joyidan davom etadi.
  * Yuborilganda yoki vaqti tugaganda saqlangan javoblar baholanadi va Attempt bo'ladi. Vaqti tugagan test ham urinish hisoblanadi,
    aks holda savollarni oldindan ko'rib olib, testni qaytadan boshlash mumkin bo'lardi.
"""
import random
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import bank
from .grading import clean_choices, grade_quiz
from .models import Question, Quiz, QuizSession

GRACE = timedelta(seconds=30)       # vaqt tugashi bilan yuborilgan javob yo'lda qolib ketmasin


class SavedAnswers:
    """grade_quiz() uchun request.POST o'rniga: saqlangan javoblar."""

    def __init__(self, answers):
        self.answers = answers

    def getlist(self, name):
        return self.answers.get(name.removeprefix("q_"), [])


def current(quiz, student):
    return QuizSession.objects.filter(quiz=quiz, student=student).first()


def start(quiz, student):
    """Yangi yoki allaqachon boshlangan test; savoli yo'q bo'lsa — None."""
    session = current(quiz, student)
    if session:
        return session
    questions = [*quiz.questions.prefetch_related("choices"), *bank.draw(quiz, student)]
    if not questions:
        return None
    if quiz.shuffle_questions:
        random.shuffle(questions)
    order = {}
    if quiz.shuffle_choices:
        for q in questions:
            ids = [c.pk for c in q.choices.all()]
            order[str(q.pk)] = random.sample(ids, len(ids))
    now = timezone.now()
    return QuizSession.objects.get_or_create(quiz=quiz, student=student, defaults={
        "started_at": now, "ends_at": now + timedelta(minutes=quiz.time_limit_minutes) if quiz.time_limit_minutes else None,
        "question_ids": [q.pk for q in questions], "choice_order": order,
    })[0]


def questions_of(session):
    """Savollar talabaga tushgan tartibda; q.shown — variantlar tartibi, q.chosen — belgilanganlari. Test orasida o'chirilgan savol tushib qoladi."""
    found = Question.objects.prefetch_related("choices").in_bulk(session.question_ids)
    questions = [found[pk] for pk in session.question_ids if pk in found]
    for q in questions:
        place = {pk: i for i, pk in enumerate(session.choice_order.get(str(q.pk), ()))}
        q.shown = sorted(q.choices.all(), key=lambda c: place.get(c.pk, len(place)))
        q.chosen = session.answers.get(str(q.pk), [])
    return questions


def is_over(session):
    return session.ends_at is not None and timezone.now() > session.ends_at + GRACE


def seconds_left(session):
    return max(0, int((session.ends_at - timezone.now()).total_seconds())) if session.ends_at else None


@transaction.atomic
def save_answer(session_id, student, question_id, values):
    """Bitta savolning javobini saqlaydi. Test yuborilgan yoki vaqti tugagan bo'lsa — None."""
    session = QuizSession.objects.select_for_update(of=("self",)).filter(pk=session_id, student=student).first()
    if session is None or is_over(session):
        return None
    question = Question.objects.filter(pk=question_id).prefetch_related("choices").first() if question_id in session.question_ids else None
    if question:
        session.answers[str(question.pk)] = clean_choices(question, values)
        session.save(update_fields=["answers"])
    return session


def finish(session_id, post=None):
    """Testni yopib baholaydi. Vaqt tugagan bo'lsa yangi javoblar olinmaydi, faqat saqlanganlari. Allaqachon yopilgan bo'lsa — None."""
    from courses.services import touch
    from gamification import services as gamification

    from .services import after_pass

    with transaction.atomic():
        session = QuizSession.objects.select_for_update(of=("self",)).filter(pk=session_id).first()
        if session is None:
            return None
        quiz, student = Quiz.objects.select_related("course", "module").get(pk=session.quiz_id), session.student
        questions, over = questions_of(session), is_over(session)
        session.delete()
        if not questions:
            return None
        source = SavedAnswers(session.answers) if over or post is None else post
        attempt = grade_quiz(quiz, student, source, session.started_at, questions, finished_at=session.ends_at if over else None)
    if not over:
        touch(student, quiz.course)
    gamification.after_attempt(attempt)
    if attempt.passed and quiz.kind != Quiz.Kind.PRETEST:
        after_pass(student, quiz.course, quiz.module)
    return attempt


def close_expired(**who):
    """Vaqti tugab, yuborilmay qolgan testlarni baholaydi. Talaba sahifalarida CourseState, o'qituvchinikida statistika va baholash chaqiradi."""
    for pk in list(QuizSession.objects.filter(ends_at__lt=timezone.now() - GRACE, **who).values_list("pk", flat=True)):
        finish(pk)
