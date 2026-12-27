#!/bin/sh
# Runs in the "backup" container; nightly.sh and fetch.sh call it (#23). /backups is the folder with
# the backups on the server. The storage's settings arrive as RCLONE_CONFIG_OFFSITE_... variables.
#   settings | lock <folder> | upload <name> | ping [fail] | list | download <name> | open <name> | check
set -eu
set -o pipefail
umask 077

need() { # need <name of a setting>...
  for setting in "$@"; do
    eval "value=\${$setting:-}"
    [ -n "$value" ] || { echo "$setting is not set, see docs/operations/offsite-backup.md" >&2; exit 2; }
  done
}
store() {
  need BACKUP_S3_BUCKET RCLONE_CONFIG_OFFSITE_ENDPOINT RCLONE_CONFIG_OFFSITE_ACCESS_KEY_ID \
    RCLONE_CONFIG_OFFSITE_SECRET_ACCESS_KEY
}
# The server's key may add files and nothing else. So no try to create the bucket, and no upload in
# parts below 5 GiB: Oracle asks for the right to overwrite for that.
export RCLONE_S3_NO_CHECK_BUCKET=true RCLONE_S3_UPLOAD_CUTOFF=5Gi
bucket=offsite:${BACKUP_S3_BUCKET:-}

case ${1:-} in
settings)
  store
  need BACKUP_LOCK_KEY BACKUP_PING_URL
  # Never the key that opens, and not the older kind of key: what that locks may become readable one
  # day, and a copied backup cannot be locked again.
  case $BACKUP_LOCK_KEY in
  age1pq1*) ;;
  *) echo "BACKUP_LOCK_KEY must be the locking key, which starts with age1pq1" >&2; exit 2 ;;
  esac
  ;;
lock) # /backups/.work/<name>/ becomes /backups/<name>.tar.age
  tar -C /backups/.work -cf - "$2" | age -r "$BACKUP_LOCK_KEY" -o "/backups/.work/$2.tar.age"
  mv "/backups/.work/$2.tar.age" "/backups/$2.tar.age"
  ;;
upload)
  store
  file=/backups/$2.tar.age
  size=$(stat -c %s "$file")
  used=$(rclone size --json "$bucket" | sed -n 's/.*"bytes":\([0-9]*\).*/\1/p')
  limit=$((${BACKUP_STORE_LIMIT_GB:-18} * 1000000000))
  if [ $((used + size)) -gt "$limit" ]; then
    echo "not uploaded: the storage holds $used bytes, and $size more would pass the limit of $limit" >&2
    exit 1
  fi
  rclone copyto --immutable "$file" "$bucket/$2.tar.age"
  there=$(rclone lsf --format s "$bucket/$2.tar.age")
  [ "$there" = "$size" ] || { echo "the storage has $there bytes of $size" >&2; exit 1; }
  echo "uploaded: $2.tar.age, $size bytes"
  ;;
ping)
  need BACKUP_PING_URL
  [ "$BACKUP_PING_URL" = none ] ||
    curl -fsS -m 10 --retry 3 -o /dev/null "$BACKUP_PING_URL${2:+/$2}"
  ;;
list)
  store
  rclone lsf --files-only --include '*.tar.age' "$bucket" | sed 's/\.tar\.age$//' | sort
  ;;
download)
  store
  rclone copyto "$bucket/$2.tar.age" "/backups/$2.tar.age"
  ;;
open) # The opening key comes in on standard input, and is never written down.
  rm -rf /backups/.work
  mkdir /backups/.work
  trap 'rm -rf /backups/.work' EXIT
  age -d -i - "/backups/$2.tar.age" | tar -C /backups/.work -xf -
  mv "/backups/.work/$2" "/backups/$2"
  ;;
check) # Can the server's key destroy a backup? Tried on a small file of its own.
  store
  file=$bucket/check-$(date -u +%Y-%m-%dT%H%M%SZ).txt
  echo first | rclone rcat "$file"
  [ "$(rclone cat "$file")" = first ] || { echo "a file could not be written and read" >&2; exit 1; }
  echo second | rclone rcat --retries 1 "$file" 2> /dev/null || true
  [ "$(rclone cat "$file")" = first ] || { echo "this key can overwrite a backup" >&2; exit 1; }
  rclone deletefile --retries 1 "$file" 2> /dev/null || true
  [ "$(rclone cat "$file" 2> /dev/null)" = first ] ||
    { echo "this key can delete a backup" >&2; exit 1; }
  echo "this key can add and read backups, and cannot overwrite or delete them"
  ;;
*)
  echo "unknown step: ${1:-}" >&2
  exit 2
  ;;
esac
