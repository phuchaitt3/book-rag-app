#!/usr/bin/env bash
# Get a backup back from outside the server and open it (#23).
#   infra/hosted/fetch.sh                       lists the backups in the storage
#   infra/hosted/fetch.sh <name or "latest"> [folder]        default: ~/book-rag-restore
# It asks for the key that opens the backups. The key is not written to a file, shown, or put in the
# command history. Then: infra/hosted/restore.sh <folder it names>.
# Steps: docs/operations/hosting.md, "Backups outside the server".
set -euo pipefail
umask 077

export BACKUP_FOLDER=${2:-$HOME/book-rag-restore}
mkdir -p "$BACKUP_FOLDER"
BACKUP_FOLDER=$(cd "$BACKUP_FOLDER" && pwd)
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

offsite() { docker compose run --rm --no-deps -T --user "$(id -u):$(id -g)" backup "$@"; }

names=$(offsite list < /dev/null)
if [[ -z ${1:-} ]]; then
  echo "$names"
  exit
fi
name=$1
[[ $name != latest ]] || name=$(tail -n 1 <<< "$names")
grep -qxF -- "$name" <<< "$names" && [[ -n $name ]] || { echo "no backup $name" >&2; exit 1; }
[[ ! -e $BACKUP_FOLDER/$name ]] || { echo "$BACKUP_FOLDER/$name is already there" >&2; exit 1; }

offsite download "$name" < /dev/null
# No prompt when the key is piped in, as in the test.
if [[ -t 0 ]]; then
  read -rsp "The key that opens the backups (nothing is shown while you paste it): " key
  echo
else
  read -r key || [[ -n $key ]]
fi
offsite open "$name" <<< "$key"
rm -f "$BACKUP_FOLDER/$name.tar.age"
echo "opened: $BACKUP_FOLDER/$name"
