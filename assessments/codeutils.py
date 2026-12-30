"""ZIP arxivdan manba kodlarni xavfsiz o'qish (diskka ochmasdan, xotirada)."""
import hashlib
import html as html_lib
import re
import zipfile
import zlib

TEXT_EXT = {
    ".py", ".java", ".js", ".jsx", ".ts", ".tsx", ".c", ".h", ".cpp", ".hpp", ".cc", ".cs", ".go", ".rs", ".php",
    ".rb", ".kt", ".swift", ".dart", ".html", ".css", ".scss", ".sql", ".sh", ".json", ".xml", ".yml", ".yaml",
    ".md", ".txt", ".vue", ".lua", ".r",
}
SKIP_DIRS = {".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build", ".idea", ".vscode", "target", "bin", "obj"}
PRE = re.compile(r"<pre[^>]*>(.*?)</pre>", re.S | re.I)
TYPED_CODE = re.compile(r"^(?:chat|kod)-(\d+)(?: \(\d+\))?\.txt$")      # faylsiz yozilgan kod: tili noma'lum
MAX_FILES = 400
MAX_FILE_BYTES = 200_000
MAX_TOTAL_BYTES = 5_000_000


def sha256_of(fileobj):
    h = hashlib.sha256()
    for chunk in iter(lambda: fileobj.read(1024 * 1024), b""):
        h.update(chunk)
    fileobj.seek(0)
    return h.hexdigest()


def read_sources(fileobj, strip_root=False):
    """[(yo'l, matn), ...] ro'yxati. Katta/binar fayllar va keraksiz papkalar o'tkazib yuboriladi.

    strip_root=True faqat GitHub arxivlari uchun: ular bitta umumiy papka (repo-HEAD/) ichida keladi."""
    items, total = [], 0
    try:
        with zipfile.ZipFile(fileobj) as zf:
            for info in zf.infolist():
                if info.is_dir() or len(items) >= MAX_FILES:
                    continue
                parts = info.filename.split("/")
                if ".." in parts or info.filename.startswith("/") or any(p in SKIP_DIRS for p in parts):
                    continue
                name = parts[-1]
                ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
                if ext not in TEXT_EXT or info.file_size > MAX_FILE_BYTES:
                    continue
                total += info.file_size
                if total > MAX_TOTAL_BYTES:
                    break
                items.append((info.filename, zf.read(info).decode("utf-8", errors="replace")))
    except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error):      # RuntimeError: parolli yoki noma'lum usulda siqilgan arxiv
        return []
    if strip_root and items and all("/" in p for p, _ in items):
        first = items[0][0].split("/")[0]
        if all(p.split("/")[0] == first for p, _ in items):
            items = [(p.split("/", 1)[1], t) for p, t in items]
    return sorted(items)


def _zip_sources(filefield, strip_root=False):
    try:
        with filefield.open("rb") as f:
            return read_sources(f, strip_root=strip_root)
    except (OSError, ValueError):
        return []


def attachment_sources(a):
    """Biriktirilgan matnli fayl yoki ZIP ichidagi fayllar: [(yo'l, matn)]"""
    if a.extension == "zip":
        return [(f"{a.name[:-4]}/{path}", text) for path, text in _zip_sources(a.file)]
    if f".{a.extension}" in TEXT_EXT and a.size <= MAX_FILE_BYTES:
        try:
            with a.file.open("rb") as f:
                return [(a.name, f.read().decode("utf-8", errors="replace"))]
        except OSError:
            pass
    return []


def _chat_sources(submission):
    """Chatdan yuborilgan kod xabarlari, matnli fayllar va ZIP ichidagilar."""
    items, codes = [], 0
    for msg in submission.chat_messages.prefetch_related("attachments"):
        if msg.is_code:
            codes += 1
            items.append((f"chat-{codes}.txt", msg.body))
        for a in msg.attachments.all():
            items += attachment_sources(a)
    return items


def code_blocks(html):
    """Muharrirda yozilgan kod bloklari (oddiy matn ko'rinishida)."""
    return [html_lib.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", code))) for code in PRE.findall(html or "")]


def typed_sources(html):
    """Javob matnida yozilgan kod bloklari: kod-1.txt, kod-2.txt"""
    return [(f"kod-{n}.txt", text) for n, text in enumerate(code_blocks(html), start=1)]


def _answer_sources(submission):
    """Dars sahifasidan yuborilgan javob: kod bloklari, matnli fayllar va ZIP ichidagilar."""
    items = typed_sources(submission.comment) if submission.method == "answer" else []
    for f in submission.files.all():
        items += attachment_sources(f)
    return items


def submission_sources(submission):
    """[(yo'l, matn)] — ish qaysi yo'l bilan yuborilgan bo'lmasin. Bir xil nomli fayllar raqamlanadi: main.py, main (2).py"""
    items = _zip_sources(submission.zip_file, strip_root=submission.method == "github") if submission.zip_file else []
    return named_once(items + _chat_sources(submission) + _answer_sources(submission))


def named_once(items):
    seen, out, total = {}, [], 0
    for path, text in items:
        total += len(text)
        if len(out) >= MAX_FILES or total > MAX_TOTAL_BYTES:
            break
        seen[path] = seen.get(path, 0) + 1
        if seen[path] > 1:
            stem, dot, ext = path.rpartition(".")
            path = f"{stem} ({seen[path]}).{ext}" if dot else f"{path} ({seen[path]})"
        out.append((path, text))
    return out
