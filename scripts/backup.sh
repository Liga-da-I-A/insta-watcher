#!/usr/bin/env bash
# Consistent copy of the SQLite database (online backup, safe while the API runs) into
# ./backups/, encrypted with a passphrase. The database holds the encrypted Instagram token and
# personal data (comments, usernames, conversations), so the copy is encrypted by default and
# the plain file never touches the host disk.
#
#   ./scripts/backup.sh                     backups/insta-watcher-<date>.db.enc (asks a passphrase)
#   BACKUP_PASSPHRASE_FILE=/root/.iw-backup-pass ./scripts/backup.sh   same, unattended (cron)
#   ./scripts/backup.sh --decrypt FILE.db.enc   writes FILE.db next to it (asks the passphrase)
#   ./scripts/backup.sh --no-encrypt        plain .db, only if you encrypt it some other way
#
# Keep .env with the backup (without the same ENCRYPTION_KEY the token inside cannot be read)
# and the passphrase somewhere else, such as your password manager. Restore: docs/deploy.md.
set -euo pipefail
cd "$(dirname "$0")/.."

CIPHER=(-aes-256-cbc -pbkdf2 -iter 600000 -md sha256)
ENCRYPT=1

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# The passphrase goes to openssl on file descriptor 3, never as an argument (it would show in
# the process list) and never echoed.
pass_args=()
open_passphrase() {
  local confirm="$1" pass pass2
  if [ -n "${BACKUP_PASSPHRASE_FILE:-}" ]; then
    [ -r "$BACKUP_PASSPHRASE_FILE" ] || die "cannot read BACKUP_PASSPHRASE_FILE=$BACKUP_PASSPHRASE_FILE"
    pass_args=(-pass "file:$BACKUP_PASSPHRASE_FILE")
    return
  fi
  { : </dev/tty; } 2>/dev/null || die "no terminal to ask the passphrase: set BACKUP_PASSPHRASE_FILE (a file with chmod 600)"
  printf 'Senha do backup: ' >/dev/tty
  IFS= read -rs pass </dev/tty; printf '\n' >/dev/tty
  [ "${#pass}" -ge 12 ] || die "use a passphrase with at least 12 characters"
  if [ "$confirm" = 1 ]; then
    printf 'De novo: ' >/dev/tty
    IFS= read -rs pass2 </dev/tty; printf '\n' >/dev/tty
    [ "$pass" = "$pass2" ] || die "the passphrases do not match"
  fi
  exec 3<<<"$pass"
  pass_args=(-pass fd:3)
}

case "${1:-}" in
  --decrypt)
    src="${2:-}"
    [ -f "$src" ] || die "usage: ./scripts/backup.sh --decrypt backups/FILE.db.enc"
    command -v openssl >/dev/null || die "openssl not found"
    out="${src%.enc}"
    [ "$out" != "$src" ] || out="$src.db"
    [ ! -e "$out" ] || die "$out already exists"
    open_passphrase 0
    umask 077
    openssl enc -d "${CIPHER[@]}" "${pass_args[@]}" -in "$src" -out "$out" \
      || { rm -f "$out"; die "wrong passphrase or damaged file"; }
    echo "$out"
    exit 0
    ;;
  --no-encrypt) ENCRYPT=0 ;;
  "") ;;
  -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
  *) die "unknown option: $1 (see --help)" ;;
esac

mkdir -p backups
chmod 700 backups
umask 077
name="insta-watcher-$(date -u +%Y%m%dT%H%M%SZ).db"

if [ "$ENCRYPT" = 1 ]; then
  command -v openssl >/dev/null || die "openssl not found (install it, or use --no-encrypt and encrypt the file yourself)"
  open_passphrase 1
fi

docker compose exec -T api python -c "
import sqlite3
src = sqlite3.connect('/data/app.db')
dst = sqlite3.connect('/tmp/backup.db')
src.backup(dst)
dst.close(); src.close()
"
trap 'docker compose exec -T api rm -f /tmp/backup.db >/dev/null 2>&1 || true' EXIT

if [ "$ENCRYPT" = 1 ]; then
  docker compose exec -T api cat /tmp/backup.db \
    | openssl enc -e "${CIPHER[@]}" -salt "${pass_args[@]}" -out "backups/$name.enc"
  chmod 600 "backups/$name.enc"
  echo "backups/$name.enc"
else
  docker compose cp "api:/tmp/backup.db" "backups/$name"
  chmod 600 "backups/$name"
  echo "warning: backups/$name is NOT encrypted. It has personal data and the encrypted token." >&2
  echo "backups/$name"
fi
