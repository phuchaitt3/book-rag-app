#!/usr/bin/env bash
# Back up the hosted copy, lock the backup and put it outside the server (#23). For cron.
#   infra/hosted/nightly.sh [folder]        default: ~/book-rag-backups
# The server holds only the key that locks. fetch.sh brings a backup back, with the key that opens.
# The newest BACKUP_KEEP (7) locked backups stay here too. The storage removes its own old ones.
# Settings and steps: docs/operations/hosting.md, "Backups outside the server".
set -euo pipefail
umask 077

export BACKUP_FOLDER=${1:-$HOME/book-rag-backups}
keep=${BACKUP_KEEP:-7}
[[ $keep =~ ^[1-9][0-9]*$ ]] || { echo "BACKUP_KEEP must be a whole number above 0" >&2; exit 2; }
mkdir -p "$BACKUP_FOLDER"
BACKUP_FOLDER=$(cd "$BACKUP_FOLDER" && pwd)
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

offsite() {
  docker compose run --rm --no-deps -T --user "$(id -u):$(id -g)" backup "$@" < /dev/null
}

exec 9> "$BACKUP_FOLDER/.lock"
flock -n 9 || { echo "another backup is running" >&2; exit 1; }

# The backup is readable in here until it is locked, so the folder goes away however this ends. One
# that a power cut left behind goes now.
work=$BACKUP_FOLDER/.work
finish() {
  local status=$?
  rm -rf "$work"
  if [[ $status != 0 ]]; then
    echo "the backup failed" >&2
    # If this message fails too, the missing one about a success raises the alarm a little later.
    offsite ping fail || true
  fi
}
trap finish EXIT
rm -rf "$work"
offsite settings

mkdir "$work"
infra/hosted/backup.sh "$work"
name=$(ls "$work")
offsite lock "$name"
rm -rf "$work"
offsite upload "$name"

find "$BACKUP_FOLDER" -mindepth 1 -maxdepth 1 -type f \
  -name '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.tar.age' |
  sort -r | tail -n "+$((keep + 1))" | while IFS= read -r old; do
    rm -f "$old"
    echo "removed the old backup $old"
  done
offsite ping
