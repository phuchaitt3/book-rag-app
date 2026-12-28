#!/usr/bin/env bash
# Bring a backup made by backup.sh into an empty hosted copy (#23).
#   infra/hosted/restore.sh <backup folder>
# It refuses a copy that has an account or a book, so it never overwrites anything. The database is
# changed over last: if a step before that fails, the copy is still empty and this can run again.
# Steps: docs/operations/hosting.md, "Back up and restore".
set -euo pipefail

backup=$(cd "${1:?usage: restore.sh <backup folder>}" && pwd)
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
(cd "$backup" && sha256sum --check --quiet SHA256SUMS)

sql() { # sql <database> <statement>
  docker compose exec -T db psql -U bookrag -d "$1" -v ON_ERROR_STOP=1 -qAt -c "$2" < /dev/null
}
rows() { # rows <table>: 0 when the table does not exist yet
  if [[ $(sql bookrag "SELECT to_regclass('$1') IS NOT NULL") == t ]]; then
    sql bookrag "SELECT count(*) FROM $1"
  else
    echo 0
  fi
}

# A database that already runs is left as it is, also when the settings changed.
docker compose up -d --no-recreate --wait db s3
refuse_if_used() {
  local books accounts
  books=$(rows public.books)
  accounts=$(rows 'auth."user"')
  if [[ $books != 0 || $accounts != 0 ]]; then
    echo "not restored: this copy already has $books book(s) and $accounts account(s)" >&2
    exit 1
  fi
}
# Before anything is stopped, so a wrong call does not take a live site down. And once more after,
# because somebody could have signed up in between.
refuse_if_used
docker compose stop proxy web api worker
refuse_if_used

sql postgres "DROP DATABASE IF EXISTS bookrag_restore"
sql postgres "CREATE DATABASE bookrag_restore TEMPLATE template0"
docker compose exec -T db pg_restore -U bookrag -d bookrag_restore --exit-on-error \
  < "$backup/database.dump"
# The sign-in keys are locked with the old copy's BETTER_AUTH_SECRET. This copy has its own secret,
# could not open them, and would give nobody a token. Without them it makes new ones. Everybody
# signs in again, with the password they had.
sql bookrag_restore "DELETE FROM auth.jwks; DELETE FROM auth.session"

files() { docker compose run --rm --no-deps -T api python -m book_rag_api.stored_files "$1"; }
files import < "$backup/files.tar"
keys=$(sql bookrag_restore "SELECT storage_key FROM books WHERE storage_key IS NOT NULL")
missing=$(files missing <<< "$keys")

sql postgres "DROP DATABASE bookrag WITH (FORCE)"
sql postgres "ALTER DATABASE bookrag_restore RENAME TO bookrag"

# Starts everything; the two migrate services bring a backup from an older version up to date.
docker compose up -d --build
# Qdrant is not in the backup. This fills it from Postgres. It gives way to the check that a worker
# makes when it starts, so try again.
for attempt in 1 2 3 4 5 6; do
  docker compose exec -T worker python -m book_rag_worker.vector_check --full < /dev/null && break
  if [[ $attempt == 6 ]]; then
    echo "restored, but the search index is not complete; run the last step again:" >&2
    echo "  docker compose exec worker python -m book_rag_worker.vector_check --full" >&2
    exit 1
  fi
  sleep 10
done
if [[ -n $missing ]]; then
  echo "restored; these books work, but their PDF was not in the backup:" >&2
  echo "$missing" >&2
fi
echo "restored: $backup"
