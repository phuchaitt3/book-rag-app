# Backups outside the server

For [#23](https://github.com/phuchaitt3/book-rag-app/issues/23). Every night the server makes a backup, locks it, and puts it into Oracle's file storage. **Checked against a test storage only, not yet against Oracle, and nothing is deployed.**

## How it works

```
server: backup.sh ──> lock (key that can only lock) ──> upload ──> Oracle's file storage, removed after 30 days
                                                          └─────> "it worked" / "it failed" ──> Healthchecks.io ──> e-mail
you:    key that opens (password manager) ──> fetch.sh ──> restore.sh ──> an empty copy
```

- **Two keys.** The locking key is on the server; it cannot open anything. The opening key is only in the owner's password manager. Whoever breaks into the server cannot read old backups. **Without the opening key no backup can be read, by anybody.**
- **The server's storage key can add and read files, not overwrite or delete them.** So an intruder cannot destroy the backups either. The storage removes old ones by its own rule.
- **No news is bad news.** The message service expects a message every day. It sends an e-mail when the server reports a failure, and also when nothing arrives (server off, schedule broken).
- **Never above the free 20 GB.** An upload that would take the storage over 18 GB is refused and reported (`BACKUP_STORE_LIMIT_GB`). With 30 backups that allows about 600 MB each. Above that, shorten the 30 days.
- The newest 7 locked backups also stay on the server (`BACKUP_KEEP`). The readable form exists there only while a backup is made.

What it does not protect against: losing the Oracle account, which takes the server and the backups together (accepted by the owner, 2026-12-26). An intruder can also fill the storage, or add a false backup: anybody with the locking key can lock one. After a break-in, restore one from before it.

## Set it up

Do the steps in your own terminal and browser, not through a chat: a chat would see the keys. The click paths come from Oracle's documentation (read 2026-12-27) and were not tried in the real console.

### 1. Make the two keys (your own Windows computer)

1. Open PowerShell and install `age`, the tool that locks and opens. Then close the window and open a new one.

   ```powershell
   winget install --id FiloSottile.age --exact
   ```

2. Make the keys:

   ```powershell
   cd $HOME
   age-keygen -pq -o backup-opening-key.txt
   age-keygen -y -o backup-locking-key.txt backup-opening-key.txt
   notepad backup-opening-key.txt
   ```

3. In Notepad, copy the whole line that starts with `AGE-SECRET-KEY-PQ-1` into a new entry of your password manager, named "book-rag backups, opening key". Close Notepad.
4. Test the copy in the password manager: copy the key **from there**, then run this. It must print `it opens`.

   ```powershell
   "it opens" | age -R backup-locking-key.txt -o test.age
   Get-Clipboard | age -d -i - test.age
   ```

5. Only when it did, delete the file and clear the clipboard history (Windows key + V, "Clear all"):

   ```powershell
   Remove-Item backup-opening-key.txt, test.age
   ```

`backup-locking-key.txt` is no secret. Keep it for step 4.

### 2. Make the storage and its key (Oracle's console)

1. **Storage.** Menu, "Storage", "Buckets", "Create bucket". Name `book-rag-backups`, tier "Standard", versioning off, scope "NAMESPACE", the rest as it is.
2. **A user for the server.** Menu, "Identity & Security", "Domains", "Default", "User management". Create a group `backup-writers`, then a user `backup-server` in that group. Nobody signs in as this user.
3. **What that user may do.** Menu, "Identity & Security", "Policies", "Create Policy", in the root compartment, "Show manual editor". Put your region for `<region>` (for example `eu-frankfurt-1`). The third rule lets the storage itself remove old backups.

   ```
   Allow group backup-writers to read buckets in tenancy where target.bucket.name='book-rag-backups'
   Allow group backup-writers to manage objects in tenancy where all {target.bucket.name='book-rag-backups', any {request.permission='OBJECT_INSPECT', request.permission='OBJECT_READ', request.permission='OBJECT_CREATE'}}
   Allow service objectstorage-<region> to manage object-family in tenancy where any {request.permission='BUCKET_INSPECT', request.permission='BUCKET_READ', request.permission='OBJECT_INSPECT', request.permission='OBJECT_DELETE'}
   ```

4. **Remove old backups.** Open the bucket, "Policies", "Lifecycle policy rules", "Create rule": target "Objects", action "Delete", 30 days, enabled.
5. **The access key.** Open the user `backup-server`, "Customer secret keys", "Generate secret key". Copy the secret now, it is shown once. The access key is in the list, in its own column.
6. **The address.** Profile menu, "Tenancy": note the "Object storage namespace". The address is `https://<namespace>.compat.objectstorage.<region>.oci.customer-oci.com`.

### 3. Make the message service (browser)

Sign up at [healthchecks.io](https://healthchecks.io) (free plan: 20 checks; it asks for an e-mail address). "Add Check", name `book-rag backup`, schedule "Simple", period 1 day, grace time 2 hours. Copy its address, `https://hc-ping.com/...`. Whoever has the address can report a false success, so treat it like a password.

### 4. Tell the server

Add these lines to `.env` on the server. The locking key is one long line, the content of `backup-locking-key.txt`.

```
BACKUP_LOCK_KEY=
BACKUP_S3_ENDPOINT=
BACKUP_S3_REGION=
BACKUP_S3_BUCKET=book-rag-backups
BACKUP_S3_ACCESS_KEY=
BACKUP_S3_SECRET_KEY=
BACKUP_PING_URL=
```

Then, in the folder of the repository:

```sh
docker compose run --rm --no-deps backup check   # must say: cannot overwrite or delete them
infra/hosted/nightly.sh                          # the first backup; ends with "uploaded: ..."
```

And every night (`crontab -e`; the path is where the repository is):

```
0 3 * * * $HOME/book-rag-app/infra/hosted/nightly.sh >> $HOME/book-rag-backup.log 2>&1
```

### 5. Open the first backup once

This shows that the key in your password manager fits. Download the newest file from the bucket in Oracle's console, copy the opening key, and run this in PowerShell, in the download folder. It must list `database.dump` and `files.tar`. Then delete both files.

```powershell
Get-Clipboard | age -d -i - -o backup.tar <the downloaded file>
tar -tf backup.tar
```

Do this on your own computer, not on the server: an intruder there could read the key while you paste it. Repeat it after a change of keys.

## Bring a backup back

On the new, empty server:

1. Do steps 1 and 2 of ["Start it"](hosting.md#start-it), and add the `BACKUP_S3_...` lines from step 4 above. If the storage's secret is lost, make a new one as in step 2.5.
2. `infra/hosted/fetch.sh` lists the backups. `infra/hosted/fetch.sh latest` (or a name from the list) downloads one and asks for the opening key. Paste it from the password manager; nothing is shown. It is not written to the disk.
3. `infra/hosted/restore.sh <the folder it names>`.
4. When the site works, remove the readable copy: `rm -r ~/book-rag-restore`. Then add the other `BACKUP_...` lines and the line for every night.

## Why it is built this way

- **The newer kind of key (`-pq`).** The makers of `age` warn that files locked with its older keys may become readable in the future, and that locking them again does not help if somebody kept a copy ([age, "Post-quantum keys"](https://github.com/FiloSottile/age#post-quantum-keys)). The older kind is refused. Ubuntu 24.04 packages version 1.1, which lacks the new keys, so the tools run in a small container from Alpine's packages.
- **`rclone` for the upload.** It sends a file from the disk without loading it into memory. The app's own code for the file store reads whole files.
- **In one piece, up to 5 GiB.** For an upload in parts Oracle requires the right to overwrite ([permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/objectstoragepolicyreference.htm)). A larger backup fails and is reported.
- **Removal after 30 days by the storage**, not by the server, because the server would need the right to delete. The price: when no backup is made for 30 days, the last one goes too. The message service reports the first missing night.
- **Healthchecks.io** rather than a mail or chat message from the server: a server that is off cannot send one.

## Checked

By the [Hosted check workflow](../../.github/workflows/hosted-check.yml), on an ARM machine, against a second copy of the file store the app uses, with keys made for the run: a copy with one book was backed up with `nightly.sh` and thrown away, and the backup was fetched, opened and restored into an empty copy with other passwords. The account signed in, both questions found the same passages, and the PDF was the same. Backing up, locking and uploading took 3 s for this one small book (one run, 2026-12-27). Also: another key does not open the backup; a storage that is too full and an opening key in the wrong place are refused and reported; nothing readable stays on the server. In one run the keys came from `age` 1.4.0, which Windows installs, and worked with the older 1.3 on the server. Step 1 was tried on Windows with a throwaway key, except for the password manager and the clipboard.

**The same against Oracle:** save the endpoint, region, access key and secret from step 2 as secrets of this repository on GitHub ("Settings", "Secrets and variables", "Actions"), named `BACKUP_S3_ENDPOINT`, `BACKUP_S3_REGION`, `BACKUP_S3_ACCESS_KEY` and `BACKUP_S3_SECRET_KEY`. Then start the workflow by hand with the storage "oracle". It also checks that the key cannot overwrite or delete. It leaves a small test backup in the bucket, so do it before the first real one.

Not checked: Oracle, the real message service, removal after 30 days, a large backup.
