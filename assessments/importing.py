"""Test savollarini fayldan o'qish: Excel (.xlsx), Word (.docx), matn (.txt) va CSV.

Natija — savollar ro'yxati (oddiy dict'lar, sessiyada saqlash mumkin). Bazaga hech narsa yozilmaydi:
o'qituvchi avval ko'rib chiqadi, keyin tasdiqlaydi (import_views.py).

Matn uchun ikki ko'rinish tushuniladi:
  1. Raqamli:  «1. Savol», «A) variant», «*B) to'g'ri variant» yoki oxirida «Javob: B»
  2. HEMIS:    variantlar ==== bilan, savollar ++++ bilan ajratiladi, to'g'ri javob oldida #
"""
import csv
import io
import logging
import re
import zipfile
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils.html import escape

from accounts.images import prepare_image
from design.texts import get_text, tr

logger = logging.getLogger(__name__)

MAX_FILE_MB = 20
MAX_UNPACKED = 200 * 1024 * 1024
MAX_QUESTIONS = 500
MAX_IMAGES = 300
MAX_COLUMNS = 40

LETTERS = "ABCDEFGHIJ"
CYRILLIC = dict(zip("АВСЕБГД", "ABCEBGD"))       # shakli o'xshash harflar: «А», «В», «С» lotincha deb olinadi
RUS_ORDER = "АБВГДЕЖЗ"
APOS = "['‘’ʻʼ`´]?"
SUP, SUB, END = "\x01", "\x02", "\x03"           # Word'dagi x² va H₂O belgilari HTML'ga yetib borguncha

QUESTION_RE = re.compile(r"^\s*(?:(?:savol|вопрос)\s*№?\s*(?=\d+\s*[.)]))?(\d{1,4})\s*(?:[.)](?!\d)|[-–]\s*(?:savol|вопрос)\s*[.:)]?)\s*(.*)$", re.I | re.S)
OPTION_RE = re.compile(r"^\s*([*#+✓]?)\s*([A-Ja-jА-ЕСа-ес])\s*[.)]\s*(.*)$", re.S)
ANSWER_RE = re.compile(rf"^\s*(?:(?:to{APOS}g{APOS}|töğ|toğ)ri\s+|правильный\s+)?(?:javob(?:lar|i)?|answer|ans|ответы?|жавоб)\s*[:\-–]\s*([A-Ja-jА-ЕСа-ес](?:[\s,;]+[A-Ja-jА-ЕСа-ес])*)\s*\.?\s*$", re.I)
EXPLAIN_RE = re.compile(r"^\s*(?:izoh|tushuntirish|tuşuntiriş|explanation|пояснение|комментарий)\s*:\s*(.*)$", re.I | re.S)
POINTS_RE = re.compile(r"^\s*(?:ball|баллы?)\s*:\s*(\d{1,3})\s*$", re.I)
COMPETENCY_RE = re.compile(r"^\s*(?:kompetensiya|компетенция)\s*:\s*(.+?)\s*$", re.I)
FENCE_RE = re.compile(r"^\s*```\s*([\w+#.-]*)\s*$")
MONO_RE = re.compile(r"consolas|courier|menlo|monaco|mono|cascadia|fira code|source code", re.I)
HEMIS_Q, HEMIS_O = re.compile(r"^\s*\+{3,}\s*$"), re.compile(r"^\s*={3,}\s*$")

LANGUAGES = {"py": "python", "js": "javascript", "ts": "typescript", "c++": "cpp", "c#": "csharp", "cs": "csharp", "html": "xml", "sh": "bash"}


@dataclass
class Line:
    text: str = ""
    images: list = field(default_factory=list)
    mono: bool = False        # Word'da kod shriftida (Consolas, Courier New…)
    strong: bool = False      # Word'da butun qator qalin / rangli / belgilangan
    warning: str = ""


# ------------------------------------------------------------------ Kontent -> HTML
class Content:
    """Savol yoki variant ichi: abzaslar, kod bloklari va rasmlar."""

    def __init__(self):
        self.parts, self.strong = [], False

    def text(self, value):
        if value.strip():
            self.parts.append(("p", value.strip()))

    def code(self, value, language=""):
        value = value.strip("\n").rstrip()
        if value:
            self.parts.append(("code", value, LANGUAGES.get(language.lower(), language.lower())))

    def line(self, line, text=None):
        """Oddiy qator; kod shriftidagi ketma-ket qatorlar bitta kod blokiga yig'iladi."""
        text = line.text if text is None else text
        if line.mono and text.strip():
            if self.parts and self.parts[-1][0] == "code":
                self.parts[-1] = ("code", f"{self.parts[-1][1]}\n{text.rstrip()}", self.parts[-1][2])
            else:
                self.parts.append(("code", text.rstrip(), ""))
        else:
            self.text(text)

    def images(self, urls):
        self.parts.extend(("img", u) for u in urls)

    def html(self):
        out = []
        for kind, value, *rest in self.parts:
            if kind == "p":
                body = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", escape(value)).replace("\n", "<br>")
                body = re.sub(f"{SUP}(.*?){END}", r"<sup>\1</sup>", body, flags=re.S)
                body = re.sub(f"{SUB}(.*?){END}", r"<sub>\1</sub>", body, flags=re.S)
                out.append(f"<p>{re.sub(f'[{SUP}{SUB}{END}]', '', body)}</p>")
            elif kind == "code":
                cls = f' class="language-{escape(rest[0])}"' if re.fullmatch(r"[\w+#.-]{1,30}", rest[0]) else ""
                out.append(f"<pre><code{cls}>{escape(value)}</code></pre>")
            else:
                out.append(f'<img src="{escape(value)}" alt="">')
        return "".join(out)

    def __bool__(self):
        return bool(self.parts)


class Draft:
    """Yig'ilayotgan savol."""

    def __init__(self, where):
        self.where, self.text, self.options = where, Content(), []       # options: [harf, Content, to'g'rimi]
        self.explanation, self.answers = Content(), []
        self.points, self.competency, self.warnings = 1, "", []

    def add_option(self, letter="", correct=False):
        content = Content()
        self.options.append([letter, content, correct])
        return content

    def _mark_answers(self, errors):
        for value in self.answers:
            letters = [o[0] for o in self.options]
            up = value.upper()
            index = None
            if up in letters:
                index = letters.index(up)
            elif CYRILLIC.get(up, up) in [CYRILLIC.get(x, x) for x in letters]:
                index = [CYRILLIC.get(x, x) for x in letters].index(CYRILLIC.get(up, up))
            if index is None:
                errors.append(tr("To'g'ri javob «{javob}» deb ko'rsatilgan, lekin bunday variant yo'q.", javob=value))
            else:
                self.options[index][2] = True

    def result(self):
        errors = []
        self.options = [o for o in self.options if o[1]]
        self._mark_answers(errors)
        if not self.text:
            errors.append(tr("Savol matni topilmadi."))
        if len(self.options) < 2:
            errors.append(tr("Kamida 2 ta javob varianti kerak."))
        elif not errors and not any(o[2] for o in self.options):
            strong = [o for o in self.options if o[1].strong]
            if strong and len(strong) < len(self.options):
                for o in strong:
                    o[2] = True
                self.warnings.append(tr("To'g'ri javob belgilanmagan edi: qalin yoki rangli yozilgan variant to'g'ri deb olindi."))
            else:
                errors.append(tr("To'g'ri javob belgilanmagan."))
        return {
            "where": self.where, "text": self.text.html(), "explanation": self.explanation.html(), "points": self.points,
            "competency": self.competency, "choices": [{"text": o[1].html(), "is_correct": bool(o[2])} for o in self.options],
            "errors": errors, "warnings": list(dict.fromkeys(self.warnings)),
        }


# ------------------------------------------------------------------ Matn (.txt, .docx)
def _split_inline_options(line):
    """«A) 1   B) 2   C) 3» bir qatorda yozilgan variantlarni ajratadi (harflar ketma-ket kelsagina)."""
    if not OPTION_RE.match(line.text) or line.images:
        return [line]
    for order in (LETTERS, RUS_ORDER):
        marks = [m for m in re.finditer(r"(?:^|(?<=\s))[*#+✓]?\s?([A-Ja-jА-Жа-ж])[)]\s*", line.text)]
        cuts, expected = [], 0
        for m in marks:
            if expected < len(order) and m.group(1).upper() == order[expected]:
                cuts.append(m.start())
                expected += 1
        if len(cuts) > 1:
            cuts.append(len(line.text))
            return [Line(line.text[a:b].strip(), warning=line.warning) for a, b in zip(cuts, cuts[1:])]
    return [line]


def _numbered(lines):
    drafts, current, target = [], None, None
    fence, buffer, blank, number = None, [], False, 0

    def start(where):
        nonlocal current, target
        current = Draft(where)
        target = current.text
        drafts.append(current)

    queue, in_code = [], False
    for line in lines:
        in_code ^= bool(FENCE_RE.match(line.text))
        queue += [line] if in_code else _split_inline_options(line)
    for line in queue:
        m = FENCE_RE.match(line.text)
        if fence is not None:
            if m:
                target.code("\n".join(buffer), fence)
                fence = None
            else:
                buffer.append(line.text)
            continue
        if m:
            if current is None:
                start(tr("{soni}-savol", soni=1))
            fence, buffer = m.group(1), []
            continue
        if not line.text.strip() and not line.images:
            blank = True
            continue
        text, extra = line.text, True
        ready = current is not None and (len(current.options) >= 2 or current.answers)
        q, o = QUESTION_RE.match(text), OPTION_RE.match(text)
        if current is not None and (a := ANSWER_RE.match(text)):
            current.answers += re.split(r"[\s,;]+", a.group(1).strip())
            extra = False
        elif current is not None and current.options and (e := EXPLAIN_RE.match(text)):
            target = current.explanation
            target.text(e.group(1))
        elif current is not None and (p := POINTS_RE.match(text)):
            current.points = max(1, int(p.group(1)))
        elif current is not None and (k := COMPETENCY_RE.match(text)):
            current.competency = k.group(1)
        elif o and current is not None:
            target = current.add_option(o.group(2).upper(), bool(o.group(1)))
            target.text(o.group(3))
            target.strong = line.strong
        elif q and (current is None or current.options or (blank and int(q.group(1)) == number + 1)):
            number = int(q.group(1))
            start(tr("{soni}-savol", soni=number))
            target.text(q.group(2))
        elif current is None or (ready and (blank or current.answers) and target is not current.explanation):
            number += 1
            start(tr("{soni}-savol", soni=number))         # raqamsiz yozilgan savollar
            target.line(line)
        else:
            target.line(line)
        if extra or line.images:
            target.images(line.images)
        if line.warning:
            current.warnings.append(line.warning)
        blank = False
    if fence is not None and target is not None:
        target.code("\n".join(buffer), fence)
        current.warnings.append(tr("Kod bloki ``` bilan yopilmagan."))
    return drafts


def _hemis(lines):
    drafts, current, target, fence, buffer = [], None, None, None, []
    for line in lines + [Line("++++")]:
        m = FENCE_RE.match(line.text)
        if fence is not None and not HEMIS_Q.match(line.text):
            if m:
                target.code("\n".join(buffer), fence)
                fence = None
            else:
                buffer.append(line.text)
            continue
        if HEMIS_Q.match(line.text):
            if fence is not None:
                target.code("\n".join(buffer), fence)
                current.warnings.append(tr("Kod bloki ``` bilan yopilmagan."))
            current = target = fence = None
            continue
        if not line.text.strip() and not line.images:
            continue
        if current is None:
            if HEMIS_O.match(line.text):
                continue
            current = Draft(tr("{soni}-savol", soni=len(drafts) + 1))
            drafts.append(current)
            target = current.text
            q = QUESTION_RE.match(line.text)
            if q and q.group(2).strip():
                line = Line(q.group(2), line.images, strong=line.strong, warning=line.warning)
        if HEMIS_O.match(line.text):
            target = current.add_option()
            continue
        if m:
            fence, buffer = m.group(1), []
            continue
        text = line.text
        if current.options and not target and text.lstrip().startswith("#"):
            current.options[-1][2] = True
            text = text.lstrip()[1:]
        if not target:
            target.strong = line.strong
        target.line(line, text)
        target.images(line.images)
        if line.warning:
            current.warnings.append(line.warning)
    return drafts


def parse_lines(lines):
    hemis = sum(1 for x in lines if HEMIS_O.match(x.text)) >= 2
    return _hemis(lines) if hemis else _numbered(lines)


# ------------------------------------------------------------------ Jadval (.xlsx, .csv, Word jadvali)
def _norm(value):
    value = re.sub(r"\s+", " ", re.sub(r"['‘’ʻʼ`´]", "", value)).strip().lower()
    return value.replace("ö", "o").replace("ğ", "g").replace("ş", "sh").replace("ç", "ch")      # yangi alifbo


def _header(row):
    """Ustun nomlaridan {maqsad: ustun raqami}. Savol ustuni va kamida 2 ta variant bo'lmasa None."""
    cols, options, wrong = {}, [], []
    for i, cell in enumerate(row):
        name = _norm(cell.text)
        if not name:
            continue
        option = re.fullmatch(r"(?:variant|javob|option|вариант)?\s*([a-j])(?:\s*(?:variant|javob))?|(?:variant|javob|option|вариант|ответ)\s*(\d{1,2})", name)
        if option:
            options.append(((option.group(1) or LETTERS[(int(option.group(2)) - 1) % 10]).upper(), i))
        elif re.match(r"(muqobil|notogri|xato|wrong|неправильн|неверн)", name):
            wrong.append(i)
        elif name in ("kod tili", "til", "language", "язык", "язык кода"):
            cols["language"] = i
        elif name in ("kod", "code", "код"):
            cols["code"] = i
        elif re.match(r"(togri|javob|correct|answer|правильн|ответ)", name):
            cols["correct"] = i
        elif re.match(r"(savol|question|test topshiri|вопрос)", name):
            cols.setdefault("text", i)
        elif name.startswith(("ball", "балл")) or name in ("points", "vazni"):
            cols["points"] = i
        elif name.startswith(("kompetensiya", "компетенци")):
            cols["competency"] = i
        elif re.match(r"(izoh|tushuntirish|explanation|пояснени|комментари)", name):
            cols["explanation"] = i
        elif name.startswith(("rasm", "картинк", "изображени")):
            cols["image"] = i
    cols["options"], cols["wrong"] = options, wrong
    enough = len(options) >= 2 or (wrong and "correct" in cols)
    return cols if "text" in cols and enough else None


def _fill(content, cell):
    """Katak matni: ``` orasidagi qism kod bo'ladi."""
    for i, part in enumerate(re.split(r"^\s*```", cell.text, flags=re.M)):
        if i % 2:
            language, _, code = part.partition("\n")
            content.code(code, language.strip())
        else:
            content.text(part)
    content.images(cell.images)


def parse_grid(rows, unit="{soni}-qator"):
    start = cols = None
    for i, row in enumerate(rows[:15]):
        cols = _header(row)
        if cols:
            start = i + 1
            break
    if not cols:
        return None
    drafts = []
    for n, row in enumerate(rows[start:], start=start + 1):
        if not any(c.text.strip() or c.images for c in row):
            continue
        cell = lambda key: row[cols[key]] if key in cols and cols[key] < len(row) else Line()     # noqa: E731
        d = Draft(tr(unit, soni=n))
        d.warnings += [c.warning for c in row if c.warning]
        _fill(d.text, cell("text"))
        d.text.code(cell("code").text, cell("language").text.strip() or "python")
        d.text.images(cell("image").images)
        _fill(d.explanation, cell("explanation"))
        d.competency = cell("competency").text.strip()
        points = cell("points").text.strip()
        if points:
            if re.fullmatch(r"\d{1,3}", points) and int(points):
                d.points = int(points)
            else:
                d.warnings.append(tr("Ball «{ball}» tushunarsiz, 1 deb olindi.", ball=points))
        for letter, i in cols["options"]:
            if i < len(row):
                _fill(d.add_option(letter), row[i])
        if cols["options"]:
            d.answers = _answers(cell("correct").text, d, [(x, row[i].text) for x, i in cols["options"] if i < len(row)])
        else:                                  # «To'g'ri javob | Muqobil javob | Muqobil javob» ko'rinishi
            _fill(d.add_option(correct=True), cell("correct"))
            for i in cols["wrong"]:
                if i < len(row):
                    _fill(d.add_option(), row[i])
        drafts.append(d)
    return drafts


def _answers(value, draft, options):
    """«B», «A, C», «2» yoki variantning o'z matni."""
    value = value.strip()
    if not value:
        return []
    same = [letter for letter, text in options if text.strip() == value]
    if same:
        return same[:1]
    parts = [p for p in re.split(r"[\s,;]+", value) if p]
    if all(re.fullmatch(r"[A-Ja-jА-ЕСа-ес][.)]?", p) for p in parts):
        return [p[0] for p in parts]
    if all(p.isdigit() for p in parts):
        letters = [letter for letter, _ in options]
        return [letters[int(p) - 1] if 0 < int(p) <= len(letters) else p for p in parts]
    return [value[:40]]


# ------------------------------------------------------------------ Fayllarni ochish
class ImageSaver:
    """Fayl ichidagi rasmlarni tekshirib saqlaydi; bir xil rasm bir marta saqlanadi."""

    def __init__(self, store):
        self.store, self.cache = store, {}

    def __call__(self, data):
        """(manzil, ogohlantirish)"""
        if data not in self.cache:
            if len(self.cache) >= MAX_IMAGES:
                return "", tr("Bitta faylda {chegara} tadan ortiq rasm bo'lmasin: qolganlari tashlab ketildi.", chegara=MAX_IMAGES)
            try:
                content, ext = prepare_image(ContentFile(data))
                self.cache[data] = (self.store(content, ext), "")
            except ValidationError:
                self.cache[data] = ("", tr("Rasm formati qo'llanmaydi. Uni PNG yoki JPG qilib, savolga qo'lda qo'shing."))
        return self.cache[data]


def _check_zip(f):
    try:
        with zipfile.ZipFile(f) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise ValidationError(get_text("quiz_msg.fayl_ichidagi_malumot_juda_katta"))
    except zipfile.BadZipFile:
        raise ValidationError(get_text("quiz_msg.fayl_ochilmadi_u_buzilgan_yoki"))
    f.seek(0)


def _cell_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _read_xlsx(f, save_image):
    from openpyxl import load_workbook

    _check_zip(f)
    drafts = []
    for sheet in load_workbook(f, data_only=True).worksheets:
        rows = [[Line(_cell_text(v)) for v in row] for row in sheet.iter_rows(max_row=MAX_QUESTIONS + 50, max_col=MAX_COLUMNS, values_only=True)]
        for image in getattr(sheet, "_images", []):
            pos = getattr(image.anchor, "_from", None)
            if pos and pos.row < len(rows) and pos.col < len(rows[pos.row]):
                url, warning = save_image(image._data())
                cell = rows[pos.row][pos.col]
                if url:
                    cell.images.append(url)
                cell.warning = cell.warning or warning
        found = parse_grid(rows)
        if found:
            drafts += found
    if not drafts:
        raise ValidationError(get_text("quiz_msg.jadvalda_savollar_topilmadi_birinchi_qatorda"))
    return drafts


def _decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _read_csv(f, save_image):
    text = _decode(f.read())
    first = text.split("\n", 1)[0]
    delimiter = max(";,\t", key=first.count)
    rows = [[Line(c) for c in row[:MAX_COLUMNS]] for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]
    drafts = parse_grid(rows)
    if not drafts:
        raise ValidationError(get_text("quiz_msg.csv_faylda_savollar_topilmadi_birinchi"))
    return drafts


def text_to_lines(text):
    return [Line(x) for x in text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n")]


class _WordNumbers:
    """Word avtomatik raqamlashi («1.», «A)») abzas matnida bo'lmaydi — ro'yxat sozlamasidan tiklaymiz."""

    def __init__(self, document):
        from docx.oxml.ns import qn

        self.qn, self.formats, self.counts = qn, {}, {}
        try:
            root = document.part.numbering_part.element
        except (KeyError, NotImplementedError):
            return
        abstract = {}
        for a in root.findall(qn("w:abstractNum")):
            levels = {}
            for lvl in a.findall(qn("w:lvl")):
                fmt = lvl.find(qn("w:numFmt"))
                levels[int(lvl.get(qn("w:ilvl")))] = fmt.get(qn("w:val")) if fmt is not None else "decimal"
            abstract[a.get(qn("w:abstractNumId"))] = levels
        for num in root.findall(qn("w:num")):
            ref = num.find(qn("w:abstractNumId"))
            self.formats[num.get(qn("w:numId"))] = abstract.get(ref.get(qn("w:val")), {}) if ref is not None else {}

    def prefix(self, paragraph):
        props, style = paragraph._p.pPr, paragraph.style
        num = props.numPr if props is not None else None
        while num is None and style is not None:
            ppr = style.element.pPr
            num = ppr.numPr if ppr is not None else None
            style = style.base_style
        if num is None or num.numId is None:
            return ""
        key, level = str(num.numId.val), num.ilvl.val if num.ilvl is not None else 0
        fmt = self.formats.get(key, {}).get(level)
        if not fmt or fmt in ("bullet", "none"):
            return ""
        counts = self.counts.setdefault(key, {})
        counts[level] = counts.get(level, 0) + 1
        for deeper in [x for x in counts if x > level]:
            del counts[deeper]
        if level or "Letter" in fmt:
            return f"{LETTERS[(counts[level] - 1) % len(LETTERS)]}) "
        return f"{counts[level]}. "


def _word_paragraph(paragraph, numbers, save_image):
    from docx.text.run import Run

    out, runs, line = [], [], Line()
    for item in paragraph.iter_inner_content():
        runs += [item] if isinstance(item, Run) else list(item.runs)
    for run in runs:
        mark = SUP if run.font.superscript else SUB if run.font.subscript else ""
        out.append(f"{mark}{run.text}{END}" if mark and run.text.strip() else run.text)
    visible = [r for r in runs if r.text.strip()]

    def stands_out(run):
        color = run.font.color.rgb if run.font.color is not None and run.font.color.type is not None else None
        return bool(run.bold or run.font.highlight_color or (color is not None and str(color) != "000000"))

    line.mono = bool(visible) and all(MONO_RE.search(r.font.name or "") for r in visible)
    line.strong = bool(visible) and all(stands_out(r) for r in visible)
    for rel in paragraph._p.xpath(".//a:blip/@r:embed"):
        part = paragraph.part.related_parts.get(rel)
        url, warning = save_image(part.blob) if part is not None else ("", "")
        if url:
            line.images.append(url)
        line.warning = line.warning or warning
    if paragraph._p.xpath(".//*[local-name()='oMath']"):
        line.warning = tr("Word formulasi o'qilmadi: uni rasm yoki oddiy matn qilib qo'shing.")
    first, *rest = (numbers.prefix(paragraph) + "".join(out)).expandtabs(4).split("\n")
    line.text = first
    return [line] + [Line(x, mono=line.mono, strong=line.strong) for x in rest]


def _read_docx(f, save_image):
    from docx import Document
    from docx.table import Table

    _check_zip(f)
    document = Document(f)
    numbers = _WordNumbers(document)
    lines, drafts = [], []
    for block in document.iter_inner_content():
        if not isinstance(block, Table):
            lines += _word_paragraph(block, numbers, save_image)
            continue
        rows = []
        for row in block.rows:
            cells = []
            for cell in row.cells[:MAX_COLUMNS]:
                parts = [x for p in cell.paragraphs for x in _word_paragraph(p, numbers, save_image)]
                cells.append(Line("\n".join(p.text for p in parts).strip(), [u for p in parts for u in p.images],
                                  warning=next((p.warning for p in parts if p.warning), "")))
            rows.append(cells)
        found = parse_grid(rows, "{soni}-jadval qatori")
        if found:
            drafts += found
        else:                                  # jadval shunchaki joylashtirish uchun: kataklar ketma-ket o'qiladi
            for row in rows:
                for cell in row:
                    lines += [*text_to_lines(cell.text), Line("", cell.images)] if cell.images else text_to_lines(cell.text)
    if drafts:
        return drafts + [d for d in parse_lines(lines) if d.options]
    return parse_lines(lines)


def _read_txt(f, save_image):
    return parse_lines(text_to_lines(_decode(f.read())))


READERS = {".xlsx": _read_xlsx, ".docx": _read_docx, ".txt": _read_txt, ".csv": _read_csv}
OLD = {".doc": "Word'da «Boshqa nom bilan saqlash» orqali .docx qilib saqlang.", ".xls": "Excel'da «Boshqa nom bilan saqlash» orqali .xlsx qilib saqlang.",
       ".pdf": "PDF'dan savollarni aniq o'qib bo'lmaydi. Word yoki Excel faylini yuklang."}


def _finish(drafts):
    if not drafts:
        raise ValidationError(get_text("quiz_msg.faylda_savollar_topilmadi_namunaga_qarab"))
    if len(drafts) > MAX_QUESTIONS:
        raise ValidationError(get_text("quiz_msg.bir_martada_tagacha_savol_yuklash", chegara=MAX_QUESTIONS))
    return [d.result() for d in drafts]


def read_file(f, store_image):
    """Yuklangan fayldan savollar ro'yxati. store_image(content, ext) rasmni saqlab, manzilini qaytaradi."""
    ext = "." + f.name.rsplit(".", 1)[-1].lower() if "." in f.name else ""
    if ext in OLD:
        raise ValidationError(get_text("quiz_msg.fayl_oqilmaydi", tur=ext, maslahat=tr(OLD[ext])))
    if ext not in READERS:
        raise ValidationError(get_text("quiz_msg.excel_xlsx_word_docx_txt"))
    if f.size > MAX_FILE_MB * 1024 * 1024:
        raise ValidationError(get_text("course_msg.fayl_hajmi_mb_dan_oshmasligi", chegara=MAX_FILE_MB))
    try:
        drafts = READERS[ext](f, ImageSaver(store_image))
    except ValidationError:
        raise
    except Exception as e:           # openpyxl/python-docx buzilgan faylda turli xatolar beradi
        logger.warning("Test fayli o'qilmadi (%s): %r", ext, e)
        raise ValidationError(get_text("quiz_msg.faylni_oqib_bolmadi_uni_qayta"))
    return _finish(drafts)


def read_text(text):
    return _finish(parse_lines(text_to_lines(text)))
