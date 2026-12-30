"""Talabaning o'z kurslari ichidan qidirish: mavzu nomi, modul nomi va dars matni.

Mavzular faqat CourseState orqali olinadi: talabaga ko'rinmaydigani bu yerga ham tushmaydi. Hali yopiq mavzu faqat nomi bo'yicha
topiladi (nomi kurs menyusida ham ko'rinib turadi), matnidan parcha chiqmaydi.

Harflar farqsiz: «o'zgaruvchi», «ozgaruvchi» va «özgaruvçi» bitta so'z.
"""
import re
from urllib.parse import quote

from django.utils.html import escape
from django.utils.safestring import mark_safe

from accounts.richtext import html_to_plain
from courses.access import CourseState, trial_open
from courses.models import Enrollment
from design.alphabet import APOSTROPHES

MAX_QUERY = 100
SHOWN = 50
AROUND = 90            # parchada topilgan so'zning ikki yonidagi belgilar
SAME = str.maketrans({"ö": "o", "Ö": "o", "ğ": "g", "Ğ": "g", "ş": "sh", "Ş": "sh", "ç": "ch", "Ç": "ch", "ё": "е", "Ё": "е", "ʹ": "", **dict.fromkeys(APOSTROPHES, "")})


def fold(text):
    return text.translate(SAME).casefold()


def query_words(q):
    """Qidiriladigan so'zlar. Ko'plik qo'shimchasi olib tashlanadi: «sikllar» deb yozgan «sikl» so'zini ham topadi."""
    words = [w for w in fold(q[:MAX_QUERY]).split() if w]
    return [w[:-3] if len(w) > 6 and w.endswith("lar") else w for w in words]


def _spans(text, words):
    """Asl matnda topilgan joylar: [(boshi, oxiri)]. Harf almashganda uzunlik o'zgaradi (ş -> sh), shuning uchun joylar harfma-harf hisoblanadi."""
    folded, place = [], []
    for n, char in enumerate(text):
        piece = fold(char)
        folded.append(piece)
        place += [n] * len(piece)
    folded = "".join(folded)
    found = sorted((place[m.start()], place[m.end() - 1] + 1) for m in re.finditer("|".join(map(re.escape, sorted(words, key=len, reverse=True))), folded))
    out = []
    for start, end in found:
        if out and start < out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out


def highlight(text, words):
    """Matn HTML'dan himoyalanadi, topilgan so'zlar <mark> ichida."""
    out, last = [], 0
    for start, end in _spans(text, words) if words else ():
        out += [escape(text[last:start]), "<mark>", escape(text[start:end]), "</mark>"]
        last = end
    return mark_safe("".join([*out, escape(text[last:])]))


def _snippet(text, words):
    """(belgilangan parcha, matndagi butun so'z) — dars matnidagi birinchi topilgan joy; topilmasa ("", "")."""
    spans = _spans(text, words)
    if not spans:
        return "", ""
    start, end = spans[0]
    left, right = max(0, start - AROUND), min(len(text), end + AROUND)
    while left and not text[left - 1].isspace() and start - left < AROUND + 20:
        left -= 1
    while right < len(text) and not text[right].isspace() and right - end < AROUND + 20:
        right += 1
    first, last = start, end
    while first and not text[first - 1].isspace():
        first -= 1
    while last < len(text) and not text[last].isspace():
        last += 1
    part = highlight(text[left:right], words)
    return mark_safe(("… " if left else "") + part + (" …" if right < len(text) else "")), text[first:last].strip(".,;:!?()[]{}«»\"")


def my_states(user, slug=""):
    """Talaba hozir o'qiyotgan, nashr qilingan kurslarning holati."""
    rows = Enrollment.objects.current().filter(student=user, course__is_published=True).select_related("course").order_by("course__title")
    if slug:
        rows = rows.filter(course__slug=slug)
    return [CourseState(user, e.course) for e in rows]


def is_open(state, topic):
    return bool(state.topic_access(topic)) or trial_open(topic)


def search(user, q, slug=""):
    """[{"course": ..., "rows": [...]}] va topilganlar soni. Nomi mos kelgan mavzular oldinda, keyin kursdagi tartibda."""
    words = query_words(q)
    if not words or len("".join(words)) < 2:
        return [], 0
    groups, total = [], 0
    for state in my_states(user, slug):
        rows = []
        for module in state.modules:
            for topic in module.topics.all():
                title, place = fold(topic.title), fold(module.title)
                acc = state.topic_access(topic)
                can_open = bool(acc) or trial_open(topic)
                text = " ".join(html_to_plain(topic.content).split()) if can_open else ""
                body = fold(text)
                if not all(w in title or w in place or w in body for w in words):
                    continue
                snippet, exact = _snippet(text, words)
                # #:~:text= — brauzer darsdagi topilgan so'zning o'ziga olib boradi (bilmaydigani shunchaki darsni ochadi)
                url = topic.get_absolute_url() + (f"#:~:text={quote(exact, safe='').replace('-', '%2D')}" if exact else "")
                rows.append({"title": highlight(topic.title, words), "module": highlight(module.title, words), "snippet": snippet,
                             "url": url if can_open else "", "reason": "" if can_open else acc.reason,
                             "rank": 0 if all(w in title for w in words) else 1 if any(w in title for w in words) else 2})
        if rows:
            total += len(rows)
            groups.append({"course": state.course, "rows": sorted(rows, key=lambda r: r["rank"])})
    left = SHOWN
    for group in groups:
        group["rows"] = group["rows"][:left]
        left -= len(group["rows"])
    return [g for g in groups if g["rows"]], total
