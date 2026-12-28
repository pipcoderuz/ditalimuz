"""Kursdan nusxa olish: butun kontent ko'chiriladi, talabalar, natijalar va sanalar ko'chirilmaydi."""
from django.db import transaction


def _clone(obj, **changes):
    """Yozuvning yangi nusxasi. Fayllar qayta yuklanmaydi: nusxa ham o'sha faylga qaraydi."""
    copy = type(obj)(**{f.attname: getattr(obj, f.attname) for f in obj._meta.concrete_fields if not f.primary_key})
    for name, value in changes.items():
        setattr(copy, name, value)
    copy.save()
    return copy


@transaction.atomic
def duplicate_course(source, slug):
    suffix = " (nusxa)"
    course = _clone(source, slug=slug, title=source.title[:200 - len(suffix)] + suffix, is_published=False, start_date=None, end_date=None)
    course.chat_responders.set(source.chat_responders.all())
    competencies = {c.pk: _clone(c, course=course) for c in source.competencies.all()}
    modules, topics = {None: None}, {None: None}
    for module in source.modules.all():
        modules[module.pk] = _clone(module, course=course, start_date=None, end_date=None)
        for topic in module.topics.all():
            topics[topic.pk] = _clone(topic, module=modules[module.pk])
            for f in topic.files.all():
                _clone(f, topic=topics[topic.pk])

    for quiz in source.quizzes.all():
        new_quiz = _clone(quiz, course=course, module=modules[quiz.module_id], topic=topics[quiz.topic_id])
        for question in quiz.questions.all():
            new_question = _clone(question, quiz=new_quiz, competency=competencies.get(question.competency_id))
            for choice in question.choices.all():
                _clone(choice, question=new_question)
    for assignment in source.assignments.all():
        new_assignment = _clone(assignment, course=course, module=modules[assignment.module_id], topic=topics[assignment.topic_id], due_date=None)
        for criterion in assignment.criteria.all():
            _clone(criterion, assignment=new_assignment)
        check = getattr(assignment, "code_check", None)
        if check:
            new_check = _clone(check, assignment=new_assignment)
            for test in check.tests.all():
                _clone(test, check_config=new_check)
    for question in source.open_questions.all():
        _clone(question, course=course, topic=topics[question.topic_id])
    return course
