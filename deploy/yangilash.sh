#!/usr/bin/env bash
# Saytni bitta buyruq bilan yangilash:   sudo deploy/yangilash.sh
#
# Tartib: yangi kod -> paketlar -> zaxira nusxa -> (migratsiya bo'lsa sayt to'xtaydi) -> migrate -> collectstatic -> restart -> tekshiruv.
# Biror bosqich xato bersa, eski kod va baza qaytariladi va sayt eski holatida ishga tushadi.
# Sayt xizmati (systemd) o'zi topiladi. Topilmasa: sudo SITE_SERVICE=nomi deploy/yangilash.sh
set -Eeuo pipefail
export PYTHONDONTWRITEBYTECODE=1

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
stop() { printf '\n\033[31mTo'"'"'xtadi: %s\033[0m\n' "$*" >&2; exit 1; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$HERE/../manage.py" ]; then PROJECT="$(cd "$HERE/.." && pwd)"; else PROJECT="$PWD"; fi
cd "$PROJECT"
[ -f manage.py ] || stop "manage.py topilmadi. Loyiha papkasida turib ishga tushiring."
[ "$(id -u)" = 0 ] || stop "sudo bilan ishga tushiring: sudo deploy/yangilash.sh"

UNITS="${UNITS:-/etc/systemd/system}"
MARK="# deploy/yangilash.sh yaratgan"

PYTHON=""
for v in venv .venv env; do [ -x "$PROJECT/$v/bin/python" ] && { PYTHON="$PROJECT/$v/bin/python"; break; }; done
[ -n "$PYTHON" ] || stop "venv topilmadi ($PROJECT/venv)."

# .env dagi qiymat (settings.py kabi: birinchi yozilgani olinadi)
from_env() { [ -f .env ] && sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" .env | head -1 | sed -e 's/[[:space:]]*$//' -e "s/^[\"']//" -e "s/[\"']\$//" || true; }

find_service() {
  local file name
  for file in "$UNITS"/*.service; do
    [ -f "$file" ] || continue
    name="$(basename "$file" .service)"
    case "$name" in ditalim-kod|ditalim-zaxira) continue ;; esac
    if grep -qF "$PROJECT" "$file" && grep -qE '^ExecStart=.*(daphne|uvicorn|gunicorn|hypercorn|runserver)' "$file"; then
      echo "$name"
    fi
  done
}

SITE="${SITE_SERVICE:-$(from_env SITE_SERVICE)}"
if [ -z "$SITE" ]; then
  found="$(find_service)"
  [ "$(printf '%s' "$found" | grep -c .)" = 1 ] || stop "Saytning systemd xizmati aniqlanmadi (topilgani: ${found:-hech biri}). .env ga SITE_SERVICE=nomi deb yozing. Nomini ko'rish: systemctl list-units --type=service"
  SITE="$found"
fi
SITE="${SITE%.service}"
RUN_USER="$(systemctl show -p User --value "$SITE")"; RUN_USER="${RUN_USER:-root}"
RUN_GROUP="$(systemctl show -p Group --value "$SITE")"; RUN_GROUP="${RUN_GROUP:-$(id -gn "$RUN_USER")}"
GIT_OWNER="$(stat -c %U .git)"

as() {                                  # as <foydalanuvchi> <buyruq...>
  local who="$1"; shift
  if [ "$who" = "$(id -un)" ]; then "$@"; else sudo -u "$who" -H --preserve-env=PYTHONDONTWRITEBYTECODE "$@"; fi
}
manage()  { as "$RUN_USER" "$PYTHON" manage.py "$@"; }
gitdo()   { as "$GIT_OWNER" git -c safe.directory="$PROJECT" "$@"; }

HELPERS=()                              # bazaga yozadigan boshqa xizmatlarimiz (kod tekshiruvchi va h.k.), hozir ishlab turganlari
for unit in "$UNITS"/ditalim-*.service; do
  unit="$(basename "$unit" .service)"
  if [ "$unit" != "$SITE" ] && systemctl is-active --quiet "$unit"; then HELPERS+=("$unit"); fi
done

BRANCH="$(gitdo rev-parse --abbrev-ref HEAD)"

fetch() {                               # git kaliti papka egasida yoki root'da saqlangan bo'lishi mumkin
  gitdo fetch origin "$BRANCH" && return
  [ "$GIT_OWNER" = root ] && return 1
  HOME=/root git -c safe.directory="$PROJECT" fetch origin "$BRANCH" || return 1
  chown -R --reference=manage.py .git
}

healthy() {                             # 30 soniya ichida sayt javob beradimi
  local port host code
  port="$(systemctl show -p ExecStart --value "$SITE" | grep -oE '(-p|--port|-b|--bind)[ =][^ ;]*' | grep -oE '[0-9]+$' | tail -1 || true)"
  host="$(from_env ALLOWED_HOSTS | tr ',' '\n' | sed 's/[[:space:]]//g; s/^\.//' | grep -vE '^(\*|localhost|127\.0\.0\.1)?$' | head -1 || true)"
  for _ in $(seq 15); do
    sleep 2
    systemctl is-active --quiet "$SITE" || continue
    [ -n "$port" ] || return 0
    code="$(curl -s -o /dev/null -m 10 -w '%{http_code}' -H "Host: ${host:-localhost}" -H 'X-Forwarded-Proto: https' "http://127.0.0.1:$port/" || true)"
    case "$code" in 2??|3??) return 0 ;; esac
  done
  echo "Sayt javob bermadi (oxirgi kod: ${code:-xizmat ishlamayapti})." >&2
  return 1
}

OLD="" DUMP="" STOPPED=""
rollback() {
  trap - ERR INT TERM
  set +e
  say "Xato chiqdi, eski holat qaytarilyapti"
  [ -n "$STOPPED" ] && systemctl stop "$SITE"
  if [ -n "$DUMP" ]; then
    manage restore_backup "$DUMP" --ha --faqat-baza || echo "DIQQAT: baza qaytmadi. Qo'lda: $PYTHON manage.py restore_backup $DUMP --faqat-baza" >&2
  fi
  if [ "$(gitdo rev-parse HEAD)" != "$OLD" ]; then
    gitdo reset --hard "$OLD"
    as "$(stat -c %U "$PYTHON_DIR")" "$PYTHON" -m pip install -q -r requirements.txt
    as "$STATIC_OWNER" "$PYTHON" manage.py collectstatic --noinput -v 0
  fi
  systemctl restart "$SITE" "${HELPERS[@]}"
  stop "yangilanmadi, sayt eski kodda ($(gitdo rev-parse --short HEAD)). Sababi yuqorida. Sayt jurnali: journalctl -u $SITE -n 50"
}

PYTHON_DIR="$(dirname "$(dirname "$PYTHON")")"
[ -d staticfiles ] && STATIC_OWNER="$(stat -c %U staticfiles)" || STATIC_OWNER="$GIT_OWNER"

install_units() {
  local file name target
  for file in deploy/ditalim-*.service deploy/ditalim-*.timer; do
    [ -f "$file" ] || continue
    name="$(basename "$file")"; target="$UNITS/$name"
    [ "$name" = ditalim-kod.service ] && ! command -v bwrap >/dev/null && continue
    if [ ! -f "$target" ] || grep -qF "$MARK" "$target"; then           # qo'lda yozilgan xizmat fayliga tegilmaydi
      { echo "$MARK"; sed -e "s|@USER@|$RUN_USER|g" -e "s|@GROUP@|$RUN_GROUP|g" -e "s|@PROJECT@|$PROJECT|g" -e "s|@PYTHON@|$PYTHON|g" "$file"; } > "$target"
    fi
  done
  systemctl daemon-reload
  for file in deploy/ditalim-*.timer; do [ -f "$file" ] && systemctl enable --now "$(basename "$file")"; done
  for file in deploy/ditalim-*.service; do
    name="$(basename "$file")"
    grep -qE '^Type=oneshot' "$file" && continue                         # taymer ishga tushiradi
    [ -f "$UNITS/$name" ] && { systemctl enable "$name"; systemctl restart "$name"; }
  done
  return 0
}

main() {
  if [ "${1:-}" = --davom ]; then
    OLD="$2"
  else
    exec 9>"/run/lock/ditalim-yangilash.lock"; flock -n 9 || stop "yangilash allaqachon ketyapti."
    say "Yangi kod olinmoqda ($BRANCH, xizmat: $SITE, foydalanuvchi: $RUN_USER)"
    changed="$(gitdo status --porcelain --untracked-files=no)"
    [ -z "$changed" ] || stop "serverda qo'lda o'zgartirilgan fayllar bor, ular ustidan yozilmaydi:
$changed"
    OLD="$(gitdo rev-parse HEAD)"
    fetch || stop "GitHub'dan kod olinmadi."
    gitdo log --oneline "HEAD..origin/$BRANCH" | head -30
    gitdo merge --ff-only -q "origin/$BRANCH" || stop "serverdagi kod GitHub'dagidan ajralib qolgan. Hech narsa o'zgartirilmadi."
    [ -f deploy/yangilash.sh ] || stop "bu versiyada deploy/yangilash.sh yo'q."
    exec bash "$PROJECT/deploy/yangilash.sh" --davom "$OLD"              # davomi yangi versiyadagi skript bilan
  fi

  trap rollback ERR INT TERM
  say "Paketlar"
  as "$(stat -c %U "$PYTHON_DIR")" "$PYTHON" -m pip install -q -r requirements.txt

  say "Zaxira nusxa (birinchi marta uzoqroq olinadi)"
  backups="$(from_env BACKUP_DIR)"; backups="${backups:-/var/backups/ditalim}"
  [ -d "$backups" ] || install -d -o "$RUN_USER" -g "$RUN_GROUP" -m 700 "$backups"
  private="$(from_env PRIVATE_MEDIA_ROOT)"; private="${private:-$PROJECT/private_media}"
  [ -d "$private" ] || install -d -o "$RUN_USER" -g "$RUN_GROUP" -m 750 "$private"
  manage backup

  if ! manage migrate --check >/dev/null 2>&1; then
    say "Baza yangilanmoqda (sayt to'xtatildi)"
    STOPPED=1; systemctl stop "$SITE" "${HELPERS[@]}"
    DUMP="$(manage backup --faqat-baza | sed -n 's/^Zaxira nusxa tayyor: .*\/\([0-9_-]*\) (.*/\1/p')"
    [ -n "$DUMP" ]
    manage migrate --noinput
  fi

  say "Static fayllar va qayta ishga tushirish"
  as "$STATIC_OWNER" "$PYTHON" manage.py collectstatic --noinput -v 0
  systemctl restart "$SITE" "${HELPERS[@]}"
  healthy
  trap - ERR INT TERM

  say "Yopiq fayllar va kunlik zaxira"
  "$PYTHON" manage.py move_private_files || echo "Eski fayllar to'liq ko'chmadi, sayt ishlayveradi. «Boshqaruv → Server holati» sahifasiga qarang."
  install_units || echo "Kunlik zaxira xizmati o'rnatilmadi."
  say "Tayyor. Versiya: $(gitdo log -1 --format='%h %s')"
}

main "$@"; exit
