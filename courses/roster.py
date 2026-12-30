"""Talabalar ro'yxatini Excel yoki CSV'dan o'qish, tekshirish va kursga qo'shish.

Fayl → read() → check() → o'qituvchi ko'radi → add(). Hisobi borlar kursga qo'shiladi, yo'qlariga login va vaqtinchalik parol ochiladi.
Parol bazada faqat xesh bo'lib turadi: ochiq holda bir marta, natija sahifasida ko'rsatiladi.
"""
import csv
import io
import re
import unicodedata

from django.contrib.auth.hashers import PBKDF2PasswordHasher, get_hasher, make_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models.functions import Lower
from django.utils.crypto import get_random_string
from django.utils.text import slugify

from accounts.models import User
from assessments.importing import _cell_text, _check_zip, _decode, _norm
from community.notify import notify_many
from design.bilingual import lazy_field
from design.texts import get_text, lazy_text, tr

from .models import Enrollment, StudentGroup
from .people import admit

MAX_ROWS, MAX_COLUMNS, MAX_MB = 300, 30, 5
FIELDS = ("last", "first", "email", "login", "phone", "group")
LIMITS = {"last": 60, "first": 60, "email": 254, "login": 150, "phone": 30, "group": 80}
HEADERS = {
    "last": ("familiya", "familiyasi", "фамилия", "last name", "surname"),
    "first": ("ism", "ismi", "имя", "first name", "name"),
    "last_first": ("fish", "fio", "фио", "familiya ism", "familiya ismi", "familiya ism sharif", "familiyasi ismi", "familiyasi ismi sharifi",
                   "familiya va ism", "фамилия имя", "фамилия имя отчество", "talaba", "talabaning fish", "студент"),
    "first_last": ("ism familiya", "ismi familiyasi", "ism va familiya", "имя фамилия", "full name"),
    "email": ("email", "e mail", "elektron pochta", "pochta", "почта", "электронная почта"),
    "login": ("login", "логин", "username"),
    "phone": ("telefon", "telefon raqami", "tel", "телефон", "номер телефона", "phone"),
    "group": ("guruh", "guruhi", "группа", "group"),
}
COLUMNS = {name: field for field, names in HEADERS.items() for name in names}
SAMPLE = [["Familiya", "Ism", "Email", "Login", "Telefon", "Guruh"],
          ["Karimova", "Malika", "malika@example.com", "", "+998 90 000 00 00", "1-guruh"],
          ["Toshmatov", "Jasur", "", "", "", "1-guruh"],
          ["Aliyeva", "Nilufar", "", "nilufar_a", "", "2-guruh"]]
PASSWORD_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"          # o'xshash belgilarsiz (l/1, o/0): qog'ozdan ko'chiriladi
CYRILLIC = {**dict(zip("абвгдезийклмнопрстуфхъыьэқҳғў", ["a", "b", "v", "g", "d", "e", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "x",
                                                      "", "i", "", "e", "q", "h", "g", "o"])),
            "ё": "yo", "ж": "j", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ю": "yu", "я": "ya", "ş": "sh", "ç": "ch", "ğ": "g", "ö": "o"}


# ------------------------------------------------------------------ O'qish
def _column(value):
    """«F.I.Sh.» va «f i sh», «E-mail» va «email» bitta ustun."""
    name = " ".join(re.sub(r"[^\w\s]", " ", _norm(value)).replace("_", " ").split())
    return COLUMNS.get(name) or COLUMNS.get(name.replace(" ", ""))


def _grids(f, ext):
    if ext == "csv":
        text = _decode(f.read())
        first = text.split("\n", 1)[0]
        yield list(csv.reader(io.StringIO(text, newline=""), delimiter=max(";,\t", key=first.count)))[:MAX_ROWS + 50]
        return
    from openpyxl import load_workbook

    _check_zip(f)
    for sheet in load_workbook(f, data_only=True).worksheets:
        yield [[_cell_text(v) for v in row] for row in sheet.iter_rows(max_row=MAX_ROWS + 50, max_col=MAX_COLUMNS, values_only=True)]


def read(f):
    """[{"n": fayldagi qator, "last": ..., "first": ..., ...}]. Ustun nomlari topilgan birinchi varaq olinadi."""
    ext = f.name.rsplit(".", 1)[-1].lower()
    if ext not in ("xlsx", "csv"):
        raise ValidationError(tr("Excel (.xlsx) yoki .csv fayl tanlang."))
    if f.size > MAX_MB * 1024 * 1024:
        raise ValidationError(get_text("course_msg.fayl_hajmi_mb_dan_oshmasligi", chegara=MAX_MB))
    try:
        grids = list(_grids(f, ext))
    except ValidationError:
        raise
    except Exception:                        # openpyxl buzilgan faylda turli xatolar beradi
        raise ValidationError(get_text("quiz_msg.faylni_oqib_bolmadi_uni_qayta"))
    for grid in grids:
        for start, row in enumerate(grid[:15]):
            columns = {}
            for i, cell in enumerate(row):
                if (field := _column(cell)) and field not in columns:
                    columns[field] = i
            if {"last", "first", "last_first", "first_last", "login", "email"} & set(columns) and len([c for c in row if c.strip()]) >= 1:
                return _people(grid[start + 1:], columns, start + 2)
    raise ValidationError(tr("Ustun nomlari topilmadi. Birinchi qatorda «Familiya», «Ism», «Email», «Login» yoki «Guruh» deb yozing."))


def _people(rows, columns, first_line):
    people = []
    for n, row in enumerate(rows, start=first_line):
        cells = {field: " ".join(row[i].split()) if i < len(row) else "" for field, i in columns.items()}
        words = (cells.pop("last_first", "") or "").split()
        if words:
            cells["last"], cells["first"] = words[0], " ".join(words[1:2])          # otasining ismi olinmaydi
        words = (cells.pop("first_last", "") or "").split()
        if words:
            cells["first"], cells["last"] = words[0], " ".join(words[1:2])
        person = {field: cells.get(field, "") for field in FIELDS}
        if any(v for k, v in person.items() if k != "group"):
            people.append({"n": n, **person})
    if not people:
        raise ValidationError(tr("Faylda talaba topilmadi."))
    if len(people) > MAX_ROWS:
        raise ValidationError(tr("Bir martada {chegara} tagacha talaba yuklanadi. Ro'yxatni bo'lib yuklang.", chegara=MAX_ROWS))
    return people


def clean(data):
    """Ko'rib chiqish sahifasidan qaytgan ro'yxat (brauzerdan keladi, shuning uchun ishonilmaydi)."""
    if not isinstance(data, list) or len(data) > MAX_ROWS:
        raise ValidationError(tr("Ro'yxat buzilgan. Faylni qaytadan yuklang."))
    rows = []
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get("n"), int) or any(not isinstance(item.get(f), str) for f in FIELDS):
            raise ValidationError(tr("Ro'yxat buzilgan. Faylni qaytadan yuklang."))
        rows.append({"n": item["n"], **{f: " ".join(item[f].split()) for f in FIELDS}})
    return rows


# ------------------------------------------------------------------ Tekshirish
def _name(last, first):
    return f"{last} {first}".strip().casefold()


def _find(row, by_login, by_email):
    """(hisob, xato). Login va email ikki xil odamniki bo'lsa — xato."""
    mine, theirs = by_login.get(row["login"].casefold()), by_email.get(row["email"].casefold(), [])
    if row["login"] and mine:
        if row["email"] and any(u.pk != mine.pk for u in theirs):
            return None, tr("Login va email ikki xil odamniki.")
        return mine, ""
    if len(theirs) > 1:
        return None, tr("Bu email bir nechta hisobda bor. Loginini yozing.")
    if theirs and row["login"]:
        return None, tr("Bu email boshqa loginli hisobda bor: {login}.", login=theirs[0].username)
    return (theirs[0] if theirs else None), ""


def _bad_value(row):
    for field, limit in LIMITS.items():
        if len(row[field]) > limit:
            return tr("Juda uzun matn: {matn}…", matn=row[field][:30])
    if row["email"]:
        try:
            validate_email(row["email"])
        except ValidationError:
            return tr("Email noto'g'ri yozilgan.")
    if row["login"]:
        try:
            User.username_validator(row["login"])
        except ValidationError:
            return tr("Loginda faqat harf, raqam va @ . + - _ belgilari bo'ladi.")
    return ""


def check(course, rows, group=None):
    """Har qatorga nima bo'lishini yozadi: row["state"] — new, existing, returned, already yoki error (sababi row["error"] da).

    group — fayldagi guruh ustuni bo'sh qatorlarga."""
    logins, emails = {r["login"].casefold() for r in rows if r["login"]}, {r["email"].casefold() for r in rows if r["email"]}
    by_login = {u.username.casefold(): u for u in User.objects.annotate(low=Lower("username")).filter(low__in=logins)}
    by_email = {}
    for u in User.objects.annotate(low=Lower("email")).filter(low__in=emails):
        by_email.setdefault(u.email.casefold(), []).append(u)
    members = {e.student_id: e for e in course.enrollments.select_related("student", "group")}
    names = {_name(e.student.last_name, e.student.first_name): e.student for e in members.values()}
    groups = {g.name.casefold(): g for g in course.groups.all()}
    seen_users, seen_new = set(), set()
    for row in rows:
        row["user"], row["error"], row["note"], row["state"] = None, _bad_value(row), "", "error"
        if not row["error"]:
            row["user"], row["error"] = _find(row, by_login, by_email)
        wanted = row["group"] or (group.name if group else "")
        row["group_name"] = groups[wanted.casefold()].name if wanted.casefold() in groups else wanted
        row["group_new"] = bool(wanted) and wanted.casefold() not in groups
        if row["error"]:
            continue
        # login ham, email ham yo'q: shu ismli talaba kursda bo'lsa, fayl qayta yuklangan deb olinadi, ikkinchi hisob ochilmaydi
        if row["user"] is None and not row["login"] and not row["email"]:
            row["user"] = names.get(_name(row["last"], row["first"]))
            if row["user"]:
                row["note"] = tr("Shu ismli talaba kursda bor. Bu boshqa odam bo'lsa, faylga login yozing.")
        if row["user"]:
            _check_account(row, members.get(row["user"].pk), seen_users)
        elif not row["first"]:
            row["error"] = tr("Ismi yozilmagan.")
        else:
            marks = {m for m in (row["login"].casefold(), row["email"].casefold()) if m} or {_name(row["last"], row["first"])}
            if marks & seen_new:
                row["error"] = tr("Faylda takrorlangan.")
            else:
                row["state"] = "new"
            seen_new |= marks
    return rows


def _check_account(row, member, seen):
    user = row["user"]
    if not user.is_student:
        row["error"] = tr("Bu hisob talabaniki emas.")
    elif not user.is_active:
        row["error"] = tr("Hisob saytda bloklangan.")
    elif member and member.access == Enrollment.Access.BLOCKED:
        row["error"] = tr("Kursda bloklangan. Avval «Talabalar» sahifasida qaytaring.")
    elif user.pk in seen:
        row["error"] = tr("Faylda takrorlangan.")
    else:
        same_group = member and (not row["group_name"] or (member.group and member.group.name == row["group_name"]))
        row["state"] = "existing" if not member else "returned" if not member.is_open else "already" if same_group else "moved"
    seen.add(user.pk)


# ------------------------------------------------------------------ Qo'shish
def make_login(first, last, taken):
    """«Malika Karimova» → malika.karimova, band bo'lsa malika.karimova2."""
    def part(word):
        word = "".join(CYRILLIC.get(c, c) for c in unicodedata.normalize("NFC", word).lower())
        return slugify(word).replace("-", "")

    base = ".".join(p for p in (part(first), part(last)) if p)[:40] or "talaba"
    login, n = base, 2
    while login in taken or User.objects.filter(username__iexact=login).exists():
        login, n = f"{base}{n}", n + 1
    taken.add(login)
    return login


def _hash(password):
    """300 ta parolni to'liq xeshlash bir necha daqiqa oladi. Parol tasodifiy (31^10 xil) bo'lgani uchun kamroq takror ham yetarli,
    talaba birinchi marta kirganda Django uni to'liq kuchda qayta xeshlaydi."""
    hasher = get_hasher()
    return hasher.encode(password, hasher.salt(), iterations=20_000) if isinstance(hasher, PBKDF2PasswordHasher) else make_password(password)


@transaction.atomic
def add(course, rows, by):
    """check() dan o'tgan qatorlarni bajaradi. Yangi hisoblarda row["password"] to'ldiriladi."""
    groups, taken, told = {g.name.casefold(): g for g in course.groups.all()}, {r["login"].casefold() for r in rows if r["login"]}, []
    for row in rows:
        row["password"] = ""
        if row["state"] == "error":
            continue
        name = row["group_name"]
        if name and name.casefold() not in groups:
            groups[name.casefold()] = StudentGroup.objects.create(course=course, name=name)
        if row["state"] == "new":
            row["password"] = get_random_string(10, PASSWORD_LETTERS)
            row["user"] = User.objects.create(
                username=row["login"] or make_login(row["first"], row["last"], taken), password=_hash(row["password"]),
                first_name=row["first"], last_name=row["last"], email=row["email"], phone=row["phone"], role=User.Role.STUDENT)
        if admit(course, row["user"], groups.get(name.casefold()), by=by) == "joined":
            told.append(row["user"])
    if course.is_published:
        notify_many(told, lazy_text("notice.added", kurs=lazy_field(course)), course.get_absolute_url())
    return rows


# ------------------------------------------------------------------ Excel fayllar
def _book(rows, widths, title):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    book = Workbook()
    sheet = book.active
    sheet.title = title
    for r, row in enumerate(rows, start=1):
        for c, value in enumerate(row, start=1):
            cell = sheet.cell(r, c, value)
            cell.data_type = "s"             # «=» bilan boshlangan ism formula bo'lib qolmasin
            if r == 1:
                cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="4F46E5")
    for column, width in zip("ABCDEFGH", widths):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def sample():
    return _book(SAMPLE, (20, 18, 28, 18, 22, 14), "Talabalar")


def passwords(rows):
    """Yangi ochilgan hisoblar: talabalarga tarqatish uchun."""
    head = [tr("Familiya"), tr("Ism"), tr("Login"), tr("Vaqtinchalik parol"), tr("Guruh")]
    return _book([head, *([r["last"], r["first"], r["user"].username, r["password"], r["group_name"]] for r in rows if r["password"])], (20, 18, 26, 22, 16), "Parollar")
