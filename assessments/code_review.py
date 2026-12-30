"""Yuborilgan kodni ko'rsatish: fayllar, ranglangan qatorlar va o'qituvchi izohlari.

Baholash bo'limida ham, ish sahifasida ham bitta bo'lak (templates/assessments/_code_view.html) ishlatiladi; fayl tanlash va
qatorga izoh yozish sahifani almashtirmaydi (assets/src/code.js).
"""
from collections import Counter, defaultdict

from accounts.richtext import highlight_lines

from . import codeutils

DOC_EXTENSIONS = (".md", ".txt", ".json", ".xml", ".yml", ".yaml")
MAX_LINES = 3000


def _first_file(paths):
    """Birinchi ochiladigan fayl: hujjat yoki sozlama emas, haqiqiy manba kodi (bo'lsa)."""
    return next((p for p in paths if not p.lower().endswith(DOC_EXTENSIONS)), paths[0] if paths else "")


def code_context(sub, manage, params):
    """params: path — ochilgan fayl, line — izoh yoziladigan qator (faqat o'qituvchida)."""
    files = dict(codeutils.submission_sources(sub))
    path = params.get("path") or _first_file(list(files))
    comments = list(sub.review_comments.select_related("author"))
    by_line, counts = defaultdict(list), Counter(c.file_path for c in comments)
    for c in comments:
        if c.file_path == path:
            by_line[c.line_start].append(c)
    # Kod Pygments bilan ranglanadi; har qator mustaqil, yopiq HTML
    lines = highlight_lines(files.get(path, ""), filename=path)[:MAX_LINES]
    line = params.get("line", "")
    return {
        "sub": sub, "manage": manage, "files": [(p, counts[p]) for p in files], "has_files": bool(files), "path": path,
        "code_rows": [{"n": n, "html": html, "comments": by_line.get(n, [])} for n, html in enumerate(lines, start=1)],
        "code_line": int(line) if manage and line.isdecimal() else 0,
        # kod javob matnining o'zida yozilgan: baholash oynasida matn bilan birga ko'rinadi, bu yerda faqat qatorga izoh uchun kerak
        "typed_only": bool(files) and sub.method == "answer" and all(codeutils.TYPED_CODE.match(p) for p in files), "has_comments": bool(comments),
        "extra_comments": [c for c in comments if c.file_path not in files],
    }
