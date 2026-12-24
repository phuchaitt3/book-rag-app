# Critical image findings without a fix (#346)

The image scan (`.github/workflows/security.yml`) blocks only critical findings that have a fix.
A critical finding without one is reviewed here and ends as fixed, removed or accepted. An
accepted one goes into `.trivyignore` with an expiry date, so the scan reports it again after that
date. The entry covers all three images: if a new part of the app starts to read XML through
libxml2, review it before the date.

| CVE | Image, package | Outcome | Look again |
|---|---|---|---|
| CVE-2026-6653 | worker, `libxml2` | accepted: the affected code gets no user data | 2027-03-24, or when Debian 13 ships a fix |
| CVE-2023-45853 | web, `zlib1g` | fixed: base image moved from Debian 12 to Debian 13 | not needed |

## CVE-2026-6653 (libxml2, worker)

- **What it is:** a use-after-free when libxml2 parses the internal DTD of a crafted XML document.
  The published effect is a crash (denial of service). Debian rates it a minor issue and plans no
  security update for Debian 13
  ([tracker](https://security-tracker.debian.org/tracker/CVE-2026-6653), read 2026-12-24).
- **Why it is in the image:** Tesseract needs `libarchive`, which needs `libxml2`. No other package
  in the image depends on it (package list of `python:3.12-slim` with the worker's Tesseract
  packages, 2026-12-24), so it cannot be removed while Tesseract stays.
- **Can a user reach it:** no path was found. The worker starts Tesseract with fixed arguments and
  passes it only a page that the app has already drawn as a picture
  (`packages/rag/src/book_rag/reading/tesseract.py`). An uploaded file never reaches Tesseract or
  `libarchive`, and no app code parses XML. This was checked by reading the code, not by an attack test.
- **If this is wrong:** the effect is a failed ingestion job; the API and web app run in other
  containers.

## CVE-2023-45853 (zlib, web)

The faulty code (MiniZip) is not part of Debian 12's `zlib1g` package, and Debian will not update
it ([tracker](https://security-tracker.debian.org/tracker/CVE-2023-45853), read 2026-12-24). Debian
13 has a fixed version, so `apps/web/Dockerfile` names `node:24-trixie-slim`.
