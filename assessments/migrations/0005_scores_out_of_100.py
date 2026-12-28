from django.db import migrations, models


def split(total, weights):
    """total ni og'irliklarga mos butun sonlarga bo'ladi; yig'indi aynan total chiqadi."""
    whole = sum(weights)
    if not whole:
        return [0 for _ in weights]
    parts = [divmod(total * w, whole) for w in weights]
    out = [p for p, _ in parts]
    for i in sorted(range(len(out)), key=lambda i: -parts[i][1])[:total - sum(out)]:
        out[i] += 1
    return out


def scale(value, top):
    return min(100, int(value * 100 / top + 0.5))


def keep_verdict(score, need, passed):
    """Yaxlitlash o'tgan talabani o'tmagan qilib qo'ymasin (va aksincha)."""
    if passed is None:
        return score
    return max(score, need) if passed else min(score, max(need - 1, 0)) if need else score


def forwards(apps, schema_editor):
    Quiz, Attempt, OpenQuestion, OpenAnswer, Assignment, Criterion, Submission, Score = (apps.get_model("assessments", name) for name in (
        "Quiz", "Attempt", "OpenQuestion", "OpenAnswer", "Assignment", "RubricCriterion", "Submission", "SubmissionScore"))

    for quiz in Quiz.objects.exclude(max_score=100):
        if quiz.max_score:
            for at in Attempt.objects.filter(quiz=quiz):
                Attempt.objects.filter(pk=at.pk).update(score=min(100, round(at.score * 100 / quiz.max_score, 1)))
            Quiz.objects.filter(pk=quiz.pk).update(pass_score=scale(quiz.pass_score, quiz.max_score))
        Quiz.objects.filter(pk=quiz.pk).update(max_score=100)

    for q in OpenQuestion.objects.exclude(max_score=100):
        if q.max_score:
            need = scale(q.pass_score, q.max_score)
            for an in OpenAnswer.objects.filter(question=q, score__isnull=False):
                OpenAnswer.objects.filter(pk=an.pk).update(score=keep_verdict(scale(an.score, q.max_score), need, an.passed))
            OpenQuestion.objects.filter(pk=q.pk).update(pass_score=need)
        OpenQuestion.objects.filter(pk=q.pk).update(max_score=100)

    for a in Assignment.objects.exclude(max_score=100):
        criteria = list(Criterion.objects.filter(assignment=a).order_by("pk"))
        top = sum(c.max_score for c in criteria) or a.max_score
        if top:
            need = scale(a.pass_score, top)
            maxima = split(100, [c.max_score for c in criteria])
            for sb in Submission.objects.filter(assignment=a, total_score__isnull=False):
                total = keep_verdict(scale(sb.total_score, top), need, sb.passed)
                rows = {s.criterion_id: s for s in Score.objects.filter(submission=sb)}
                # mezon ballari yangi og'irlikda, yig'indisi umumiy ballga teng bo'lsin
                scores = [min(m, scale(rows[c.pk].score, c.max_score) * m // 100) if c.pk in rows and c.max_score else 0 for c, m in zip(criteria, maxima)]
                diff = total - sum(scores)
                for i, c in enumerate(criteria):
                    if c.pk in rows:
                        step = max(-scores[i], min(diff, maxima[i] - scores[i]))
                        diff -= step
                        Score.objects.filter(pk=rows[c.pk].pk).update(score=scores[i] + step)
                Submission.objects.filter(pk=sb.pk).update(total_score=total, percent=total)
            for c, m in zip(criteria, maxima):
                Criterion.objects.filter(pk=c.pk).update(max_score=m)
            Assignment.objects.filter(pk=a.pk).update(pass_score=need)
        Assignment.objects.filter(pk=a.pk).update(max_score=100)


class Migration(migrations.Migration):
    """Hamma test, topshiriq va savol 100 ballik tizimga o'tadi; qo'yilgan baholar ham shunga mos o'zgaradi (o'tgan-o'tmagani saqlanadi).

    Orqaga qaytarilganda ballar 100 ballikda qoladi: eski maksimal ballar saqlanmaydi."""

    dependencies = [("assessments", "0004_relative_due")]

    operations = [
        migrations.AlterField("openquestion", "max_score", models.PositiveSmallIntegerField("Maksimal ball", default=100)),
        migrations.AlterField("openquestion", "pass_score", models.PositiveSmallIntegerField("O'tish uchun minimal ball", default=60)),
        migrations.RunPython(forwards, migrations.RunPython.noop, elidable=False),
    ]
