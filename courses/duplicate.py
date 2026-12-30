"""Kursdan nusxa olish: butun kontent ko'chiriladi, talabalar, natijalar va sanalar ko'chirilmaydi."""
from django.db import transaction

from design.bilingual import originals
from gamification.services import copy_achievements


def _clone(obj, **changes):
    """Yozuvning yangi nusxasi. Fayllar qayta yuklanmaydi: nusxa ham o'sha faylga qaraydi."""
    copy = type(obj)(**{f.attname: getattr(obj, f.attname) for f in obj._meta.concrete_fields if not f.primary_key})
    for name, value in changes.items():
        setattr(copy, name, value)
    copy.save()
    return copy


@transaction.atomic
@originals()
def duplicate_course(source, slug):
    def named(title, suffix):
        return title and title[:200 - len(suffix)] + suffix

    course = _clone(source, slug=slug, title=named(source.title, " (nusxa)"), title_ru=named(source.title_ru, " (копия)"), is_published=False, start_date=None, end_date=None,
                    groups_divided=False, trial_topic=None)
    course.co_teachers.set(source.co_teachers.all())
    course.chat_responders.set(source.chat_responders.all())
    competencies = {c.pk: _clone(c, course=course) for c in source.competencies.all()}
    modules, topics = {None: None}, {None: None}
    for module in source.modules.all():
        modules[module.pk] = _clone(module, course=course, start_date=None, end_date=None)
        for topic in module.topics.all():
            # Ochilish vaqti eski kursniki: nusxada bunday mavzu qoralama bo'lib turadi, aks holda o'zi ochilib ketardi
            opening = {} if topic.is_open else {"publish_at": None, "announced": False}
            topics[topic.pk] = _clone(topic, module=modules[module.pk], **opening)
            for f in topic.files.all():
                _clone(f, topic=topics[topic.pk])

    if source.trial_topic_id:
        course.trial_topic = topics.get(source.trial_topic_id)
        course.save(update_fields=["trial_topic"])

    def clone_question(question, **home):
        new = _clone(question, topic=topics.get(question.topic_id), competency=competencies.get(question.competency_id), **home)
        for choice in question.choices.all():
            _clone(choice, question=new)

    quizzes, assignments = {}, {}
    for quiz in source.quizzes.all():
        new_quiz = quizzes[quiz.pk] = _clone(quiz, course=course, module=modules[quiz.module_id], topic=topics[quiz.topic_id])
        for rule in quiz.draws.all():
            _clone(rule, quiz=new_quiz, topic=topics.get(rule.topic_id), competency=competencies.get(rule.competency_id))
        for question in quiz.questions.all():
            clone_question(question, quiz=new_quiz)
    for question in source.bank_questions.filter(archived=False):
        clone_question(question, bank=course)
    for assignment in source.assignments.all():
        new_assignment = assignments[assignment.pk] = _clone(assignment, course=course, module=modules[assignment.module_id], topic=topics[assignment.topic_id], due_date=None)
        for criterion in assignment.criteria.all():
            _clone(criterion, assignment=new_assignment)
        for f in assignment.key_files.all():
            _clone(f, assignment=new_assignment)
        check = getattr(assignment, "code_check", None)
        if check:
            new_check = _clone(check, assignment=new_assignment)
            for test in check.tests.all():
                _clone(test, check_config=new_check)
    for question in source.open_questions.all():
        new_question = _clone(question, course=course, topic=topics[question.topic_id])
        for f in question.key_files.all():
            _clone(f, question=new_question)
    copy_achievements(source, course, quiz=quizzes, assignment=assignments, topic=topics)
    return course
