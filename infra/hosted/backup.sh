#!/usr/bin/env bash
# Save the database and the uploaded PDFs of the hosted copy, while it runs (#23).
#   infra/hosted/backup.sh [folder]        default: ~/book-rag-backups
# Each run makes a folder named after its time (UTC). The newest BACKUP_KEEP (7) stay.
# Steps, and how to bring one back: docs/operations/hosting.md, "Back up and restore".
#
# A backup holds the accounts (addresses, password hashes) and every uploaded book. Keep it private.
set -euo pipefail
umask 077

folder=${1:-$HOME/book-rag-backups}
keep=${BACKUP_KEEP:-7}
[[ $keep =~ ^[1-9][0-9]*$ ]] || { echo "BACKUP_KEEP must be a whole number above 0" >&2; exit 2; }
mkdir -p "$folder"
folder=$(cd "$folder" && pwd)
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

name=$(date -u +%Y-%m-%dT%H%M%SZ)
# Under another name until it is complete, so half a backup is never taken for a whole one.
part=$folder/.partial-$name
mkdir "$part"
trap 'rm -rf "$part"' EXIT

# The database first. An upload stores its file before its row, so every book in the dump has its
# file in the store. Only a book deleted in the seconds between the two steps comes back without it.
docker compose exec -T db pg_dump -U bookrag -d bookrag --format=custom > "$part/database.dump"
docker compose run --rm --no-deps -T api python -m book_rag_api.stored_files export \
  < /dev/null > "$part/files.tar"

# Both can be read to the end.
docker compose exec -T db pg_restore --file=- < "$part/database.dump" > /dev/null
tar -tf "$part/files.tar" > /dev/null
{
  echo "made: $name"
  echo "app version: $(git rev-parse HEAD 2> /dev/null || echo unknown)"
} > "$part/info.txt"
(cd "$part" && sha256sum database.dump files.tar info.txt > SHA256SUMS)
mv "$part" "$folder/$name"
echo "backup: $folder/$name"

# Only folders with this script's kind of name are ever removed.
find "$folder" -mindepth 1 -maxdepth 1 -type d \
  -name '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z' |
  sort -r | tail -n "+$((keep + 1))" | while IFS= read -r old; do
    rm -rf "$old"
    echo "removed the old backup $old"
  done
