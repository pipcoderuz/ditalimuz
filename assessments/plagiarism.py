"""Plagiat nazorati: bitta savol yoki topshiriq bo'yicha talabalarning ishlarini solishtirish (testdan boshqa hammasi).

Faqat `check_plagiarism` yoqilgan savol va topshiriqlarda ishlaydi, odatda o'chiq. Ish kelganda check_work(), o'qituvchi tekshiruvni
yoqqanda scan() chaqiriladi. Matnlarni solishtirish — similarity.py. Aynan bir xil fayl (PDF, rasm, ZIP) va bir xil GitHub repozitoriysi
100% hisoblanadi. O'chirib qo'yilsa, avval topilganlar saqlanib qoladi, yangi ishlar tekshirilmaydi.
"""
import html as html_lib
import logging
import re
import zipfile
import zlib
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.urls import reverse

from accounts.models import PlatformSettings
from accounts.richtext import html_to_plain, to_html
from community.models import ChatAttachment
from design.texts import lazy_text

from . import codeutils
from .github import parse_repo
from .models import Assignment, OpenQuestion, PlagiarismFlag, Submission, WorkFingerprint
from .similarity import CODE, TEXT, Print, build_parts, compare, rows_of

logger = logging.getLogger(__name__)

KINDS = {"topshiriq": Assignment, "savol": OpenQuestion}
REOPEN_STEP = 10          # «asossiz» deb yopilgan juftlik o'xshashligi shuncha foizga oshsa, qayta ochiladi
MAX_DOCX_XML = 20 * 1024 * 1024
TEXT_FILES = (".txt", ".md")
CHAT_CODE = re.compile(r"^chat-\d+(?: \(\d+\))?\.txt$")
# Kutubxona, sozlama va avtomatik yaratilgan fayllar hammada bir xil bo'ladi
IGNORED = re.compile(r"(\.min\.\w+|\.(json|xml|ya?ml)|(^|/)(manage|wsgi|asgi|__init__)\.py|(^|/)migrations/.*|(^|/)(jquery|bootstrap)[^/]*)$", re.I)
PRE = re.compile(r"<pre[^>]*>(.*?)</pre>", re.S | re.I)
FILE_LINE = re.compile(r'<p>📎 <a href="[^"]*?/chat/fayl/(\d+)/">.*?</a></p>', re.S)


# ------------------------------------------------------------------ Savol yoki topshiriq
def item_of(work):
    return work.assignment if isinstance(work, Submission) else work.question


def item_kind(item):
    return "topshiriq" if isinstance(item, Assignment) else "savol"


def _works(item):
    return item.submissions if isinstance(item, Assignment) else item.answers


def _field(work):
    return "submission" if isinstance(work, Submission) else "answer"


def latest_works(item):
    """Har bir talabaning oxirgi ishi."""
    latest = {}
    for work in _works(item).select_related("student", "fingerprint").order_by("-submitted_at", "-id"):
        latest.setdefault(work.student_id, work)
    return list(latest.values())


def sent_at(work):
    """Ish qachon yuborilgani. Ochiq savol javobida submitted_at baholanganda ham o'zgaradi, shuning uchun birinchi xabar vaqti olinadi."""
    if isinstance(work, Submission):
        return work.submitted_at
    room = work.question.chat_rooms.filter(student_id=work.student_id).first()
    first = room.messages.filter(sender_id=work.student_id).order_by("id").first() if room else None
    return first.created_at if first else work.submitted_at


# ------------------------------------------------------------------ Ishning matni va kodi
def _html_items(html):
    """HTML matn: kod bloklari kod, qolgani matn sifatida solishtiriladi."""
    html = to_html(html)
    codes = [("", html_lib.unescape(re.sub(r"<[^>]+>", "", code)), CODE) for code in PRE.findall(html)]
    return [("", html_to_plain(PRE.sub("\n", html)), TEXT), *codes]


def _docx_text(attachment):
    try:
        with attachment.file.open("rb") as f, zipfile.ZipFile(f) as zf:
            info = zf.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML:
                return ""
            xml = zf.read(info).decode("utf-8", errors="replace")
    except (KeyError, OSError, RuntimeError, zipfile.BadZipFile, zlib.error):
        return ""
    lines = ("".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", p)) for p in re.split(r"</w:p>", xml))
    return html_lib.unescape("\n".join(line for line in lines if line.strip()))


def _file_items(sources):
    return [
        (path, text, TEXT if path.lower().endswith(TEXT_FILES) and not CHAT_CODE.match(path) else CODE)
        for path, text in sources if not IGNORED.search(path)
    ]


def _attachments(work):
    if isinstance(work, Submission):
        return list(ChatAttachment.objects.filter(message__submission=work))
    ids = [int(pk) for pk in FILE_LINE.findall(work.text)]
    return list(ChatAttachment.objects.filter(pk__in=ids, message__sender_id=work.student_id))


def work_parts(work):
    """Ishning solishtiriladigan qismlari: kod, matn va Word fayllar."""
    files = _attachments(work)
    if isinstance(work, Submission):
        items = _file_items(codeutils.submission_sources(work))
        if work.method == Submission.Method.CHAT:      # faqat gap yozgan talabaning ishi izohda turadi
            items += _html_items(FILE_LINE.sub("", work.comment))
    else:
        items = _html_items(FILE_LINE.sub("", work.text)) + _file_items(s for a in files for s in codeutils.attachment_sources(a))
    items += [(a.name, _docx_text(a), TEXT) for a in files if a.extension == "docx"]
    return build_parts(items)


def _file_hashes(work):
    """{xesh: nom} — matni o'qilmaydigan fayllar (PDF, rasm, arxiv). O'qituvchi mavzuga qo'ygan fayl hisobga olinmaydi."""
    hashes, topic = {}, item_of(work).topic
    given = {}
    for f in topic.files.all() if topic else ():
        given.setdefault(f.size, []).append(f.file)
    for a in _attachments(work):
        if f".{a.extension}" in codeutils.TEXT_EXT or not a.size:
            continue
        try:
            with a.file.open("rb") as f:
                digest = codeutils.sha256_of(f)
            for original in given.get(a.size, ()):
                with original.open("rb") as f:
                    if codeutils.sha256_of(f) == digest:
                        break
            else:
                hashes[digest] = a.name
        except OSError:
            continue
    if isinstance(work, Submission) and work.method == Submission.Method.ZIP and work.zip_sha256:
        hashes[work.zip_sha256] = work.zip_file.name.rsplit("/", 1)[-1]
    return hashes


def skip_grams(item):
    """Topshiriq shartida berilgan matn va kod: ularni takrorlash plagiat emas."""
    html = item.description if isinstance(item, Assignment) else item.text
    return frozenset(g for part in build_parts(_html_items(html)) for g in part.grams)


# ------------------------------------------------------------------ Solishtirish
@dataclass
class Prepared:
    work: object
    print: Print
    files: dict
    repo: str


def _prepare(work, skip):
    saved = getattr(work, "fingerprint", None)
    if saved is None:
        repo = parse_repo(work.github_url) if isinstance(work, Submission) else None
        data = {"rows": rows_of(work_parts(work)), "files": _file_hashes(work), "repo": "/".join(repo).lower() if repo else ""}
        comparable = Print(data["rows"], skip).comparable or bool(data["repo"])
        saved, _ = WorkFingerprint.objects.update_or_create(**{_field(work): work}, defaults={"data": data, "comparable": comparable})
    data = saved.data
    return Prepared(work, Print(data["rows"], skip), data["files"], data["repo"])


def _similarity(a, b):
    """(ball, tafsilotlar); tafsilotlarda a va b — har bir ishning necha foizi ikkinchisida ham borligi."""
    pa, pb = compare(a.print, b.print) if a.print.comparable and b.print.comparable else (0.0, 0.0)
    details = {"a": pa, "b": pb}
    same = a.files.keys() & b.files.keys()
    if same:
        details["file"] = a.files[min(same)]
    if a.repo and a.repo == b.repo:
        details["repo"] = a.repo
    return (100.0 if same or "repo" in details else max(pa, pb)), details


def _save(item, flags, one, two, threshold):
    """Juftlik natijasini yozadi. Yangi topilgan yoki qayta ochilgan bo'lsa, belgini qaytaradi."""
    one, two = sorted((one, two), key=lambda p: p.work.pk)
    score, details = _similarity(one, two)
    works = (one.work, two.work)
    known = flags.get(frozenset(w.student_id for w in works), [])
    flag = next((f for f in known if f.works == works), known[-1] if known else None)
    same_works = flag is not None and flag.works == works
    if score < threshold:
        if same_works and flag.status != PlagiarismFlag.Status.CONFIRMED:      # ish o'zgardi, endi o'xshash emas
            flag.delete()
        return None
    if flag is None:
        prefix = _field(one.work)
        owner = {"assignment" if isinstance(item, Assignment) else "question": item}
        return PlagiarismFlag.objects.create(**owner, **{f"{prefix}_a": works[0], f"{prefix}_b": works[1]}, score=score, details=details)
    if flag.status == PlagiarismFlag.Status.CONFIRMED and not same_works:
        return None
    reopened = flag.status == PlagiarismFlag.Status.DISMISSED and score >= flag.score + REOPEN_STEP
    if reopened:
        flag.status = PlagiarismFlag.Status.OPEN
    prefix = _field(one.work)
    setattr(flag, f"{prefix}_a", works[0])
    setattr(flag, f"{prefix}_b", works[1])
    flag.score, flag.details = score, details
    flag.save()
    return flag if reopened else None


def _known_flags(item):
    flags = {}
    for f in item.plagiarism_flags.select_related("submission_a", "submission_b", "answer_a", "answer_b").order_by("id"):
        flags.setdefault(frozenset(w.student_id for w in f.works), []).append(f)
    return flags


def _lock(item):
    """Bir vaqtda kelgan ikki ish bir-birini ko'rmay qolmasin."""
    type(item).objects.select_for_update(no_key=True).get(pk=item.pk)


def check_work(work):
    """Yangi yoki to'ldirilgan ishni boshqa talabalarning oxirgi ishlari bilan solishtiradi. Yangi topilgan belgilarni qaytaradi.

    Tekshiruvdagi xato talabaning ishini yuborishga xalaqit bermaydi."""
    item = item_of(work)
    try:
        with transaction.atomic():
            WorkFingerprint.objects.filter(**{_field(work): work}).delete()
            work._state.fields_cache.pop("fingerprint", None)
            if not item.check_plagiarism:
                return []
            _lock(item)
            skip, threshold, known = skip_grams(item), PlatformSettings.get().plagiarism_threshold, _known_flags(item)
            mine = _prepare(work, skip)
            others = [_prepare(w, skip) for w in latest_works(item) if w.student_id != work.student_id]
            found = [f for other in others if (f := _save(item, known, mine, other, threshold))]
    except Exception:
        logger.exception("Plagiat tekshiruvi bajarilmadi: %s %s", _field(work), work.pk)
        return []
    _notify(item, work, found)
    return found


def scan(item):
    """Yuborib bo'lingan hamma ishni solishtiradi (tekshiruv yoqilganda). Yangi topilgan juftliklar sonini qaytaradi."""
    with transaction.atomic():
        _lock(item)
        skip, threshold, known = skip_grams(item), PlatformSettings.get().plagiarism_threshold, _known_flags(item)
        WorkFingerprint.objects.filter(Q(submission__assignment=item) if isinstance(item, Assignment) else Q(answer__question=item)).delete()
        ready = [_prepare(w, skip) for w in latest_works(item)]
        return sum(1 for n, a in enumerate(ready) for b in ready[n + 1:] if _save(item, known, a, b, threshold))


def _notify(item, work, found):
    from community.notify import notify_many
    from courses.access import teachers_of

    if not found:
        return
    best = max(found, key=lambda f: f.score)
    other = next(w for w in best.works if w.student_id != work.student_id).student
    values = {"ism": work.student.display_name, "topshiriq": item_title(item)}
    text = (lazy_text("notice.plagiat_ogohlantirishi_va_kodlari_oxshash", boshqa_ism=other.display_name, ball=f"{best.score:.0f}", **values)
            if len(found) == 1 else lazy_text("notice.plagiat_bir_nechta", soni=len(found), n=len(found), **values))
    notify_many(teachers_of(item.course, work.student), text, reverse("assessments:plagiarism_open", args=[best.pk]))


def item_title(item):
    from accounts.richtext import excerpt

    return item.title if isinstance(item, Assignment) else excerpt(item.text, 12)


# ------------------------------------------------------------------ Guruhlar
@dataclass
class Group:
    """Bir-biriga o'xshash ishlar: A~B va B~C bo'lsa, uchalasi bitta guruh."""

    item: object
    works: dict = field(default_factory=dict)       # {talaba_id: ish}
    flags: list = field(default_factory=list)

    @property
    def score(self):
        return max(f.score for f in self.flags)

    @property
    def students(self):
        return [w.student for w in self.works.values()]

    @property
    def title(self):
        return item_title(self.item)

    @property
    def url(self):
        return pair_url(*self.works.values()) if len(self.works) == 2 else reverse("assessments:plagiarism_group", args=[self.flags[0].pk])

    @property
    def flag(self):
        return self.flags[0]


def pair_url(a, b):
    item = item_of(a)
    return reverse("assessments:plagiarism_pair", args=[item_kind(item), item.pk, a.student_id, b.student_id])


FLAG_RELATIONS = ("assignment__course", "question__course", "question__topic", "submission_a__student", "submission_b__student",
                  "answer_a__student", "answer_b__student")


def flags_for(user):
    """O'qituvchi ko'ra oladigan belgilar: ikki talabadan biri o'ziniki bo'lsa yetarli (courses/access.py). Administratorga — hammasi."""
    from courses.access import visible_enrollments
    from courses.models import Course

    flags = PlagiarismFlag.objects.select_related(*FLAG_RELATIONS)
    if not user.is_platform_admin:
        seen = visible_enrollments(user, include_closed=True).filter(course__in=Course.objects.managed_by(user))
        mine = Q()
        for item, work in (("assignment", "submission"), ("question", "answer")):
            for side in "ab":
                mine |= Q(Exists(seen.filter(course=OuterRef(f"{item}__course"), student=OuterRef(f"{work}_{side}__student"))))
        flags = flags.filter(mine)
    return flags


def group_flags(flags):
    """Belgilarni guruhlarga yig'adi; o'xshashligi yuqori guruh oldinda. Belgilar bitta holatda bo'lishi kerak."""
    groups = {}                                     # {(savol/topshiriq, talaba_id): Group}
    for f in flags:
        key = (item_kind(f.item), f.item.pk)
        ends = [groups.get((key, w.student_id)) for w in f.works]
        group = ends[0] or ends[1] or Group(f.item)
        if ends[0] and ends[1] and ends[0] is not ends[1]:
            ends[0].works.update(ends[1].works)
            ends[0].flags += ends[1].flags
        for w in f.works:
            group.works.setdefault(w.student_id, w)
        group.flags.append(f)
        for student_id in group.works:
            groups[key, student_id] = group
    unique = {id(g): g for g in groups.values()}.values()
    return sorted(unique, key=lambda g: (-g.score, -len(g.works)))


def group_of(flag, user):
    """Shu belgi turgan guruh (holati bir xil belgilar ichida). O'qituvchi ko'ra olmaydigan juftliklar kirmaydi."""
    flags = flags_for(user).filter(status=flag.status, assignment=flag.assignment_id, question=flag.question_id)
    return next(g for g in group_flags(flags) if any(f.pk == flag.pk for f in g.flags))


def open_groups(user):
    return len(group_flags(flags_for(user).filter(status=PlagiarismFlag.Status.OPEN)))


def notes_for(work):
    """Baholash sahifalari uchun: shu ishga o'xshash ishlar, [{student, score, url, status}]. Asossiz deb yopilgani ko'rsatilmaydi."""
    item = item_of(work)
    if not hasattr(item, "_plagiarism_flags"):
        item._plagiarism_flags = list(
            item.plagiarism_flags.exclude(status=PlagiarismFlag.Status.DISMISSED).select_related(*FLAG_RELATIONS))
    notes = []
    for f in item._plagiarism_flags:
        if work in f.works:
            other = next(w for w in f.works if w != work)
            notes.append({"student": other.student, "score": f.score, "url": pair_url(work, other), "status": f.status})
    return notes
