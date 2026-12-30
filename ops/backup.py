"""Zaxira nusxa: baza, media/, private_media/ va .env.

BACKUP_DIR ichida har nusxa alohida oddiy papka: 2026-12-29_030000/{baza.dump, media/, private_media/, env}.
O'zgarmagan fayl oldingi nusxadagi bilan bitta joyni egallaydi (hardlink), shuning uchun har kungi nusxa diskni to'ldirmaydi.
Yozib bo'linmagan nusxa ".yozilmoqda" bilan tugaydi va tiklashda taklif qilinmaydi.
"""
import os
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

from .files import private_root

NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")
PART = ".yozilmoqda"
FREE_RESERVE = 200 * 1024 * 1024


class BackupError(Exception):
    pass


def folder():
    return Path(settings.BACKUP_DIR)


def all_backups():
    """Tayyor nusxalar, yangisi oldinda."""
    try:
        return sorted((p for p in folder().iterdir() if NAME.match(p.name) and p.is_dir()), reverse=True)
    except OSError:
        return []


def taken_at(path):
    return timezone.make_aware(datetime.strptime(path.name, "%Y-%m-%d_%H%M%S"))


def run(args):
    """PostgreSQL buyrug'i. Parol buyruq satrida ko'rinmaydi, muhit orqali beriladi."""
    db = connection.settings_dict
    env = {**os.environ, "PGPASSWORD": str(db["PASSWORD"]), "PGHOST": str(db["HOST"]), "PGPORT": str(db["PORT"]), "PGUSER": str(db["USER"])}
    try:
        done = subprocess.run(args, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise BackupError(f"{args[0]} topilmadi. Serverga o'rnating: sudo apt install postgresql-client") from None
    if done.returncode:
        raise BackupError(f"{args[0]}: {done.stderr.strip()[-1500:]}")
    return done.stdout


def _database_size():
    if connection.vendor != "postgresql":
        return 0
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        return cursor.fetchone()[0]


def _dump_database(target):
    name = str(connection.settings_dict["NAME"])
    if connection.vendor == "postgresql":
        dump = target / "baza.dump"
        run(["pg_dump", "--format=custom", "--no-owner", "--no-privileges", f"--file={dump}", name])
        if "TABLE DATA" not in run(["pg_restore", "--list", str(dump)]):       # nusxa haqiqatan o'qiladimi
            raise BackupError("Baza nusxasi bo'sh chiqdi.")
        return dump
    dump = target / "baza.sqlite3"
    connection.ensure_connection()
    with closing(sqlite3.connect(dump)) as copy:
        connection.connection.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("Baza nusxasi buzuq chiqdi.")
    return dump


def _same(a, b):
    try:
        x, y = a.stat(), b.stat()
    except OSError:
        return False
    return x.st_size == y.st_size and x.st_mtime_ns == y.st_mtime_ns


def _copy_tree(source, target, previous):
    """Yangi egallangan joyni (bayt) qaytaradi. Nusxa olinayotganda o'chirib yuborilgan fayl xato emas."""
    added = 0
    for base, _dirs, names in os.walk(source):
        inside = Path(base).relative_to(source)
        (target / inside).mkdir(parents=True, exist_ok=True)
        for name in names:
            src, dst, old = Path(base, name), target / inside / name, previous and previous / inside / name
            if src.is_symlink() or not src.is_file():
                continue
            if old and _same(src, old):
                try:
                    os.link(old, dst)
                    continue
                except OSError:                    # disk hardlinkni qo'llamaydi
                    pass
            try:
                shutil.copy2(src, dst)
            except FileNotFoundError:
                continue
            added += dst.stat().st_size
    return added


def _new_bytes(source, previous):
    return sum(Path(base, n).stat().st_size for base, _d, names in os.walk(source) for n in names
               if Path(base, n).is_file() and not (previous and _same(Path(base, n), previous / Path(base).relative_to(source) / n)))


def create(files=True):
    """Yangi nusxa oladi. files=False — faqat baza (yangilash paytidagi qisqa to'xtash uchun). (papka, qo'shilgan bayt)"""
    root = folder()
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(root, 0o700)
    except PermissionError:
        if not os.access(root, os.W_OK | os.X_OK):
            raise BackupError(f"{root} papkasiga yozib bo'lmayapti. Uni sayt foydalanuvchisi nomiga yarating yoki .env da BACKUP_DIR ni o'zgartiring.") from None
    for old in root.glob(f"*{PART}"):                       # avvalgi uzilib qolgan nusxa
        if timezone.now().timestamp() - old.stat().st_mtime > 24 * 3600:
            shutil.rmtree(old, ignore_errors=True)

    sources = [("media", Path(settings.MEDIA_ROOT)), ("private_media", private_root())] if files else []
    previous = {name: next((b / name for b in all_backups() if (b / name).is_dir()), None) for name, _ in sources}
    need = _database_size() + sum(_new_bytes(path, previous[name]) for name, path in sources) + FREE_RESERVE
    free = shutil.disk_usage(root).free
    if free < need:
        raise BackupError(f"Diskda joy yetmaydi: {need // 2**20} MB kerak, {free // 2**20} MB bor.")

    name = f"{timezone.localtime():%Y-%m-%d_%H%M%S}"
    part = root / (name + PART)
    part.mkdir(mode=0o700)
    try:
        size = _dump_database(part).stat().st_size
        for label, path in sources:
            size += _copy_tree(path, part / label, previous[label])
        env = settings.BASE_DIR / ".env"
        if env.exists():
            shutil.copyfile(env, part / "env")
            os.chmod(part / "env", 0o600)
        part.rename(root / name)
    except OSError as exc:
        raise BackupError(f"Nusxani yozib bo'lmadi: {exc}") from exc
    finally:
        shutil.rmtree(part, ignore_errors=True)
    return root / name, size


def keep(backups, now):
    """Qoladiganlar: oxirgi BACKUP_DAYS kundagi hammasi, undan oldingi BACKUP_WEEKS haftadan bittadan (eng yangisi). Oxirgi fayl nusxasi doim qoladi."""
    chosen, weeks = set(backups[:1]), set()
    full = [b for b in backups if (b / "media").is_dir() or (b / "private_media").is_dir()]
    chosen.update(full[:1])
    for b in backups:
        age = now - taken_at(b)
        if age <= timedelta(days=settings.BACKUP_DAYS):
            chosen.add(b)
        elif b in full and age <= timedelta(days=settings.BACKUP_DAYS + 7 * settings.BACKUP_WEEKS):
            week = taken_at(b).isocalendar()[:2]
            if week not in weeks:
                weeks.add(week)
                chosen.add(b)
    return chosen


def prune():
    backups = all_backups()
    stay = keep(backups, timezone.now())
    for b in backups:
        if b not in stay:
            shutil.rmtree(b)


def restore(backup, files=True):
    """Bazani shu nusxadagi holatga qaytaradi (hammasi bitta tranzaksiyada) va yo'q bo'lib qolgan fayllarni joyiga qo'yadi.

    Nusxadan keyin yuklangan fayllar o'chirilmaydi. Nechta fayl qaytganini beradi."""
    if connection.vendor == "postgresql":
        dump = backup / "baza.dump"
        if not dump.is_file():
            raise BackupError(f"{dump} topilmadi.")
        name = str(connection.settings_dict["NAME"])
        with connection.cursor() as cursor:
            cursor.execute("SELECT c.relkind::text, quote_ident(c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                           "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') "
                           "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')")
            kinds = {"r": "TABLE", "p": "TABLE", "v": "VIEW", "m": "MATERIALIZED VIEW"}
            drops = "".join(f"DROP {kinds[kind]} IF EXISTS public.{table} CASCADE;\n" for kind, table in cursor.fetchall())
        connection.close()
        sql = folder() / f"tiklash-{os.getpid()}"
        sql.mkdir(mode=0o700)
        try:
            (sql / "1.sql").write_text(drops)
            run(["pg_restore", "--no-owner", "--no-privileges", f"--file={sql / '2.sql'}", str(dump)])
            run(["psql", "--quiet", "--no-psqlrc", "--single-transaction", "--set=ON_ERROR_STOP=1", f"--file={sql / '1.sql'}", f"--file={sql / '2.sql'}", name])
        finally:
            shutil.rmtree(sql, ignore_errors=True)
    else:
        dump = backup / "baza.sqlite3"
        if not dump.is_file():
            raise BackupError(f"{dump} topilmadi.")
        connection.ensure_connection()
        with closing(sqlite3.connect(dump)) as copy:
            copy.backup(connection.connection)
    returned = 0
    for label, target in (("media", Path(settings.MEDIA_ROOT)), ("private_media", private_root())) if files else ():
        for base, _dirs, names in os.walk(backup / label):
            for name in names:
                src = Path(base, name)
                dst = target / src.relative_to(backup / label)
                if not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    returned += 1
    return returned
