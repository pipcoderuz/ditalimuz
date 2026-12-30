"""Bitta kurs statistikasi: talabalar kursning qayerida turibdi, qancha o'qigan va kirish testiga nisbatan qancha o'sgan.

Hamma hisob butun kurs uchun bir necha so'rovda bajariladi, talabalar soni so'rovlar sonini oshirmaydi.
"""
from collections import Counter, defaultdict
from datetime import timedelta

from django.db.models import Prefetch
from django.utils import timezone

from accounts.models import User
from assessments.models import Assignment, Attempt, AttemptAnswer, OpenAnswer, Quiz, Submission
from assessments.sessions import close_expired
from courses.models import Enrollment, Topic, TopicProgress
from courses.points import course_points, item_scores, topic_points
from design.texts import get_text, tr

IDLE_DAYS = 7
NO_GENDER = "none"
SORTS = ("progress", "score", "growth", "activity", "name")


def average(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def percent(earned, possible):
    return round(earned / possible * 100, 1) if possible else None


# ------------------------------------------------------------------ Kompetensiyalar o'sishi
def growth_by_student(course, scores, student=None):
    """{talaba_id: {"attempt", "pre", "now", "delta", "comps": {kompetensiya_id: (kirish %, hozir %)}}}.

    «Hozir» umumiy ko'rsatkichda — kursdagi BAHOLANGAN ishlar o'rtachasi (kurs balidan farqli: hali qilinmagan ish 0 hisoblanmaydi,
    aks holda kurs o'rtasidagi talaba "pasaygan" ko'rinardi), kompetensiyada — shu kompetensiyaga bog'langan test savollari
    (har testning eng yaxshi urinishi). scores: {talaba_id: {ish: ball}}."""
    who = {"student": student} if student else {}
    first, best = {}, {}
    for at in Attempt.objects.filter(quiz__course=course, **who).select_related("quiz").order_by("submitted_at", "id"):
        if at.quiz.kind == Quiz.Kind.PRETEST:
            first.setdefault(at.student_id, at)
        elif (at.student_id, at.quiz_id) not in best or at.score > best[at.student_id, at.quiz_id].score:
            best[at.student_id, at.quiz_id] = at
    chosen = {at.pk: (at.student_id, stage) for stage, found in enumerate((first, best)) for at in found.values()}
    sums = defaultdict(lambda: [0.0, 0.0])
    answers = (AttemptAnswer.objects.filter(attempt__quiz__course=course, **({"attempt__student": student} if student else {}))
               .values_list("attempt", "question__competency", "points_earned", "question__points"))
    for attempt_id, comp_id, earned, points in answers:
        if attempt_id in chosen:
            total = sums[(*chosen[attempt_id], comp_id)]
            total[0] += earned
            total[1] += points
    out = {}
    for sid in {*first, *(s for s, _ in best), *scores}:
        pre = first[sid].percent if sid in first else None
        out[sid] = {"attempt": first.get(sid), "pre": pre, "now": average(scores.get(sid, {}).values()), "comps": {}}
        out[sid]["delta"] = difference(pre, out[sid]["now"])
    for (sid, stage, comp_id), (earned, points) in sums.items():
        pair = out[sid]["comps"].setdefault(comp_id, [None, None])
        pair[stage] = percent(earned, points)
    return out


def difference(pre, now):
    return round(now - pre, 1) if pre is not None and now is not None else None


def competency_names(course):
    names = {c.id: c.name for c in course.competencies.all()}
    names[None] = tr("Umumiy (kompetensiyasiz savollar)")
    return names


def group_growth(course, rows):
    """Guruh o'sishi. Faqat ikkala natijasi ham bor talabalar solishtiriladi, aks holda o'rtachalar turli odamlarniki bo'lib qoladi."""
    paired = [r for r in rows if r["growth"]["delta"] is not None]
    pre, now = average(r["growth"]["pre"] for r in paired), average(r["growth"]["now"] for r in paired)
    comps = []
    for comp_id, name in competency_names(course).items():
        pairs = [p for r in rows if (p := r["growth"]["comps"].get(comp_id)) and None not in p]
        if pairs:
            a, b = average(p[0] for p in pairs), average(p[1] for p in pairs)
            comps.append({"name": name, "pre": a, "final": b, "delta": difference(a, b), "students": len(pairs), "practice": None})
    return {"pre": pre, "now": now, "delta": difference(pre, now), "students": len(paired), "comps": comps,
            "rows": sorted(paired, key=lambda r: -r["growth"]["delta"])}


# ------------------------------------------------------------------ Talaba kursning qayerida
def course_steps(course):
    """Kurs bosqichlari tartib bilan: kirish testi, modul mavzulari, modulning majburiy ishlari, yakuniy ishlar."""
    quizzes, assignments = list(course.quizzes.all()), list(course.assignments.all())

    def works(module_id, kind):
        found = [(f"quiz-{q.pk}", q) for q in quizzes if q.kind == kind and q.module_id == module_id and (q.required or not module_id)]
        return found + [(f"assignment-{a.pk}", a) for a in assignments
                        if a.kind == kind and a.module_id == module_id and (a.required or not module_id)]

    steps = [{"key": f"quiz-{q.pk}", "stage": "pretest", "module": None, "item": q} for q in quizzes if q.kind == Quiz.Kind.PRETEST][:1]
    for m in course.modules.prefetch_related(Prefetch("topics", Topic.objects.live())):
        for key, item in [(f"topic-{t.pk}", t) for t in m.topics.all()] + works(m.pk, Quiz.Kind.MODULE):
            steps.append({"key": key, "stage": f"m-{m.pk}", "module": m, "item": item})
    for key, item in works(None, Quiz.Kind.FINAL):
        steps.append({"key": key, "stage": "final", "module": None, "item": item})
    return steps


def _finished_steps(course, student=None):
    """({talaba_id: tugatgan qadamlari}, {talaba_id: tekshirilishi kutilayotgan topshiriqlari})"""
    who, done, waiting = {"student": student} if student else {}, defaultdict(set), defaultdict(set)
    for sid, pk in TopicProgress.objects.filter(topic__module__course=course, **who).values_list("student", "topic"):
        done[sid].add(f"topic-{pk}")
    for sid, pk, kind, passed in Attempt.objects.filter(quiz__course=course, **who).values_list("student", "quiz", "quiz__kind", "passed"):
        if passed or kind == Quiz.Kind.PRETEST:
            done[sid].add(f"quiz-{pk}")
    for sid, pk, status, passed in Submission.objects.filter(assignment__course=course, **who).values_list("student", "assignment", "status", "passed"):
        if passed:
            done[sid].add(f"assignment-{pk}")
        elif status == Submission.Status.SUBMITTED:
            waiting[sid].add(f"assignment-{pk}")
    return done, waiting


def _position(enrollment, steps, done, waiting):
    """Talaba hozir turgan qadam. Tekshirilayotgan ishni kutib turmaydi: undan keyingi qadam bo'lsa, o'shanisi ko'rsatiladi."""
    if enrollment.status == Enrollment.Status.COMPLETED:
        return {"stage": "done", "step": None, "waiting": False}
    if not enrollment.started_at:
        return {"stage": "start", "step": None, "waiting": False}
    left = [s for s in steps if s["key"] not in done]
    if not left:
        return {"stage": "final", "step": None, "waiting": False}
    step = next((s for s in left if s["key"] not in waiting), None)
    return {"stage": (step or left[0])["stage"], "step": step or left[0], "waiting": step is None}


def student_rows(course, student=None, enrollments=None):
    """Har bir yozilish uchun bitta qator. enrollments — ko'rinadigan talabalar (courses/access.py); student — bitta talaba, chiqarilgan bo'lsa ham."""
    close_expired(quiz__course=course)
    if student:
        enrollments = Enrollment.objects.filter(course=course, student=student)
    elif enrollments is None:
        enrollments = Enrollment.objects.current().filter(course=course)
    enrollments = enrollments.select_related("student", "course", "group")
    steps, (done, waiting) = course_steps(course), _finished_steps(course, student)
    scores, points = item_scores(course, student), course_points(course, student)
    growth = growth_by_student(course, scores, student)
    topics, now, rows = {s["key"] for s in steps if s["key"].startswith("topic-")}, timezone.now(), []
    for e in enrollments:
        sid = e.student_id
        read = len(topics & done[sid])
        position = _position(e, steps, done[sid], waiting[sid])
        rows.append({
            "e": e, "student": e.student, "topics_done": read, "topics_total": len(topics), "progress": round(read / len(topics) * 100) if topics else 0,
            "scores": scores.get(sid, {}), "score": points.get(sid), "position": position,
            "state": {"done": "completed", "start": "not_started"}.get(position["stage"], "learning"),
            "idle": position["stage"] not in ("done", "start") and bool(e.last_activity_at) and e.last_activity_at < now - timedelta(days=IDLE_DAYS),
            "growth": growth.get(sid) or {"attempt": None, "pre": None, "now": None, "delta": None, "comps": {}},
        })
    return rows


# ------------------------------------------------------------------ Filtrlar
def stage_names(course):
    names = {"start": get_text("numbers.boshlamagan_2")}
    if course.pretest:
        names["pretest"] = get_text("common.kirish_testi")
    names.update({f"m-{m.pk}": m.title for m in course.modules.all()})
    names["final"] = get_text("numbers.stage_final")
    names["done"] = get_text("common.yakunlagan")
    return names


def filter_rows(rows, q="", gender="", state="", stage="", group=""):
    words = q.lower().split()
    if words:
        rows = [r for r in rows if all(w in f"{r['student'].display_name} {r['student'].username}".lower() for w in words)]
    if gender == NO_GENDER or gender in User.Gender.values:
        rows = [r for r in rows if (r["student"].gender or NO_GENDER) == gender]
    if group == "none" or group.isdigit():
        rows = [r for r in rows if str(r["e"].group_id or "none") == group]
    if state == "idle":
        rows = [r for r in rows if r["idle"]]
    elif state in ("not_started", "learning", "completed"):
        rows = [r for r in rows if r["state"] == state]
    if stage:
        rows = [r for r in rows if r["position"]["stage"] == stage]
    return rows


def sort_rows(rows, sort):
    rows = sorted(rows, key=lambda r: r["student"].display_name.lower())
    if sort == "name":
        return rows
    value = {
        "score": lambda r: r["score"], "growth": lambda r: r["growth"]["delta"],
        "activity": lambda r: r["e"].last_activity_at and r["e"].last_activity_at.timestamp(),
    }.get(sort, lambda r: r["progress"])
    return sorted(rows, key=lambda r: (value(r) is None, -(value(r) or 0)))


def summary(rows):
    n, genders = len(rows), Counter(r["student"].gender or NO_GENDER for r in rows)
    states = Counter(r["state"] for r in rows)
    return {
        "total": n, "learning": states["learning"], "completed": states["completed"], "not_started": states["not_started"],
        "completed_percent": round(states["completed"] / n * 100) if n else 0, "idle": sum(r["idle"] for r in rows),
        "progress": round(sum(r["progress"] for r in rows) / n) if n else 0, "score": average(r["score"] for r in rows),
        "female": genders[User.Gender.FEMALE], "male": genders[User.Gender.MALE], "no_gender": genders[NO_GENDER],
    }


def stage_counts(course, rows):
    """Har bosqichda nechta talaba turibdi (bo'sh bosqichlar ham ko'rinadi)."""
    counts, n = Counter(r["position"]["stage"] for r in rows), len(rows)
    return [{"key": key, "name": name, "count": counts[key], "percent": round(counts[key] / n * 100) if n else 0}
            for key, name in stage_names(course).items() if counts[key] or key != "final" or course.quizzes.filter(kind="final").exists() or course.final_assignment]


# ------------------------------------------------------------------ Bitta talaba: mavzular va ballar
def score_sheet(course, row):
    """Modullar, mavzular va ularning ishlari — hammasi bitta jadvalda. Mavzu bali — courses/points.py dagi qoida bo'yicha."""
    from assessments.models import OpenQuestion

    student, scores = row["student"], row["scores"]
    pending = {f"assignment-{pk}" for pk in Submission.objects.filter(assignment__course=course, student=student, status=Submission.Status.SUBMITTED)
               .values_list("assignment", flat=True)}
    pending |= {f"question-{pk}" for pk in OpenAnswer.objects.filter(question__course=course, student=student, status=OpenAnswer.Status.SUBMITTED)
                .values_list("question", flat=True)}
    done = dict(TopicProgress.objects.filter(student=student, topic__module__course=course).values_list("topic", "completed_at"))
    by_place = defaultdict(list)

    def add(place, kind, obj, label):
        key = f"{kind}-{obj.pk}"
        by_place[place].append({"key": key, "obj": obj, "kind": kind, "label": label, "score": scores.get(key), "pending": key in pending})

    for q in course.quizzes.exclude(kind=Quiz.Kind.PRETEST):
        add(("topic", q.topic_id) if q.kind == Quiz.Kind.TOPIC else (q.kind, q.module_id), "quiz", q, get_text("common.test_2"))
    for a in course.assignments.all():
        add(("topic", a.topic_id) if a.kind == Assignment.Kind.TOPIC else (a.kind, a.module_id), "assignment", a, get_text("common.topshiriq_2"))
    for oq in OpenQuestion.objects.filter(course=course):
        add(("topic", oq.topic_id), "question", oq, get_text("common.savol_2"))

    points = topic_points(course, student).get(student.pk, {})
    current, modules = row["position"]["step"], []
    for m in course.modules.prefetch_related(Prefetch("topics", Topic.objects.live())):
        topics = [{"topic": t, "done": done.get(t.pk), "works": by_place["topic", t.pk],
                   "score": points.get(t.pk),
                   "current": bool(current) and current["key"] == f"topic-{t.pk}"} for t in m.topics.all()]
        works = by_place["module", m.pk]
        modules.append({"module": m, "topics": topics, "works": works, "topics_done": sum(bool(t["done"]) for t in topics)})
    return {"modules": modules, "final": by_place["final", None]}
