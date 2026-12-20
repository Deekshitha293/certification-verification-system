# Certificate Verification System: complete project report (interview preparation)

> **How to use this file:** paste all of it into a new Claude chat. Then paste the prompt from
> [Section 22](#22-prompt-to-paste-into-claude-for-mock-interviews) underneath. Everything here
> describes the code on branch `claude/pensive-dirac-sloj1p`, commit `01a831d`.

---

## Contents
1. [One-line, 30-second and 2-minute pitches](#1-pitches)
2. [The problem and the users](#2-the-problem-and-the-users)
3. [How the project evolved (history and decisions)](#3-how-the-project-evolved)
4. [Guiding principles](#4-guiding-principles)
5. [Architecture overview](#5-architecture-overview)
6. [Technology stack and why each piece was chosen](#6-technology-stack-and-why)
7. [End-to-end data flow](#7-end-to-end-data-flow)
8. [The verification pipeline in detail](#8-the-verification-pipeline-in-detail)
9. [Platform by platform: Udemy, NPTEL, Coursera, others](#9-platform-by-platform)
10. [Fake-site and link detection](#10-fake-site-and-link-detection)
11. [Name matching](#11-name-matching)
12. [Duplicate detection](#12-duplicate-detection)
13. [Teacher workflow: batches, review, finalize](#13-teacher-workflow)
14. [Reports and the verification package](#14-reports-and-the-verification-package)
15. [Data model (database schema)](#15-data-model)
16. [Background jobs, concurrency and crash recovery](#16-background-jobs-concurrency-and-crash-recovery)
17. [Security and privacy](#17-security-and-privacy)
18. [Retention, backup and restore](#18-retention-backup-and-restore)
19. [Windows packaging and running locally](#19-windows-packaging-and-running-locally)
20. [Testing and verification](#20-testing-and-verification)
21. [Real bugs found and fixed](#21-real-bugs-found-and-fixed)
22. [Prompt to paste into Claude for mock interviews](#22-prompt-to-paste-into-claude-for-mock-interviews)
23. [Limitations and honest status](#23-limitations-and-honest-status)
24. [Trade-offs and alternatives considered](#24-trade-offs-and-alternatives-considered)
25. [Cost and how it would scale](#25-cost-and-how-it-would-scale)
26. [Numbers cheat sheet](#26-numbers-cheat-sheet)
27. [Likely interview questions with answer points](#27-likely-interview-questions-with-answer-points)
28. [Glossary](#28-glossary)

---

## 1. Pitches

**One line.** A local, zero-cost web app that tells teachers which of their students' online-course
certificates (Udemy, NPTEL, Coursera, …) are genuine or fake. It checks each certificate against
the issuer's own official record and explains every decision.

**30 seconds.** Students submit course certificates through Google Forms or Microsoft Forms. Some of
them are edited in Photoshop or Canva, belong to someone else, or point to fake "verification"
websites. Teachers can't check hundreds by hand. My system does the following:

* takes the form responses sheet or the uploaded files
* reads each certificate (PDF text, OCR, QR codes)
* checks the verification link
* fetches the issuer's official copy
* compares name, course, ID and even pixels

Each certificate is labelled **Genuine**, **Fake** or **Needs review**, with evidence. It marks
something Fake only on hard evidence, and the teacher always has the final say. It runs on a
normal Windows laptop, with no cloud and no cost.

**2 minutes.** Add these points to the 30-second version:

* **Architecture:** Flask app, SQLite database, local file storage, a background worker built on a
  database-backed job queue (no Redis), and Tesseract OCR run locally.
* **Verification:**
  * Udemy is checked against Udemy's official certificate store and tested live.
  * NPTEL checks the roll number and the certificate's own official QR link.
  * Coursera reads the public verify page. Because Coursera isn't validated yet, it never says
    Fake automatically.
* **Teacher workflow:** batch states Draft → Processing → Needs Review → Completed, a
  side-by-side review screen with keyboard shortcuts, finalize-to-lock, duplicate detection across
  batches, and two downloads: an Excel sheet and a summary PDF.
* **Operations:** one-click Windows setup, a first-run wizard, demo mode, retention policy, and
  validated backup/restore.
* **Quality:** 116 automated tests plus a real browser walkthrough.

---

## 2. The problem and the users

**Who uses it:** teachers, class advisors and evaluators in Indian colleges. Students must complete
online courses (NPTEL/SWAYAM is common in India, plus Udemy and Coursera) and submit the
certificates. Submissions arrive in bulk, typically through:
* **Google Forms**, which gives a responses sheet (CSV/XLSX) and a Google Drive folder of uploaded
  files, downloadable as a ZIP
* **Microsoft Forms**, which gives an Excel sheet
* individual hand-ins: one link or one file

**How students cheat** (what the system catches):

| Trick | How it is detected | Result |
|---|---|---|
| Fake verification website (`udemy-certificate-verify.in`, `c0ursera.net`, raw IP, Unicode look-alike/punycode) | Link domain compared with the issuer's real domains; brand name inside a non-official host; short links followed | **Fake** |
| Invented certificate ID | Looked up at the issuer's official store, which has no such ID (only for validated platforms) | **Fake** |
| Real certificate with the **name or course edited** | OCR of the upload vs the issuer's official copy, plus a pixel diff that names the changed region | **Fake** |
| Someone else's genuine certificate | Name on the issuer's record vs the student's name from the form | **Fake** |
| Certificate re-typed in an editor | Genuine Udemy PDFs are image-only; typed text layer and editor metadata (Canva, Word, iLovePDF…) flagged | Warning → Needs review |
| Same certificate submitted by two students | Same ID, identical file hash, or visually identical image, across batches | Needs review (Fake only on a clear identity conflict) |
| NPTEL roll number edited | Roll number on the upload vs the roll on the official copy from the certificate's own NPTEL link | **Fake** if read from an exact text layer; otherwise warning |

**Why "Needs review" matters:** a false accusation hurts a real student. So uncertainty is
**never** reported as Fake. Uncertain cases include:
* the issuer's site is down
* the platform is unsupported or not yet validated
* the scan is blurry
* the name matches only partly
* the name comes only from the file name

---

## 3. How the project evolved

| Commit | What happened |
|---|---|
| `97d4d53` Initial commit (Feb 2025) | A tiny Flask `app.py` (32 lines) and one HTML page. A prototype only. |
| `0a5b1a4` Rebuild as a fake course-certificate detector | Reviewed the original and listed its problems. Rebuilt around the real use case: Udemy/Coursera verification, OCR, link analysis, batch upload from Forms, Excel/PDF reports. |
| `37c24ae` Use made-up certificate IDs in tests | Removed real certificate IDs from tests for privacy. Real IDs still exist in old git history; this is a known issue, and making the repo private is recommended. |
| `5d57b01` Local-first, zero-cost architecture | Moved to SQLAlchemy Core + SQLite, a storage abstraction, a persistent DB job queue with crash recovery, staff accounts (scrypt, lockout, roles, audit log), the teacher review workflow, Docker, LAN mode, and a Cost & Infrastructure section in the README. |
| `01a831d` Phase 4: Windows, workflow, NPTEL, backup | Added the following: |

What Phase 4 added:
* one-click Windows scripts and a first-run wizard
* dashboard and demo mode
* Draft/Processing/Needs Review/Completed batch states, with finalize/reopen
* the review screen with keyboard shortcuts
* the NPTEL verifier, and the Coursera "unvalidated" policy
* duplicate categories with visual matching
* the retention setting, validated backup/restore, Excel sheet and summary PDF downloads
* the README split into For Teachers / For Developers
* tests expanded to 116

**Requirements and decisions taken along the way:**
* **Zero recurring cost, local-first.** No cloud, no paid API, no AI key. Any feature that could
  cost money must first be reported: the service, why it is needed, the free alternative, free-tier
  limits, the paid cost, and whether it can be postponed.
* **Priority order:**
  1. accuracy
  2. avoiding false accusations
  3. teacher workflow
  4. privacy/security
  5. local reliability
  6. scalability
  7. cloud
* An identity taken **only from the file name** stays Needs review, never Fake.
* Branding is configurable; no college name is hard-coded.
* The target machine is a Windows laptop.
* Platform priority: NPTEL → Coursera → LinkedIn → Credly.
* No real certificate samples were available, so all tests use synthetic certificates.
* "Simple + secure + reliable + explainable + maintainable"; do not over-engineer.

---

## 4. Guiding principles

1. **Fake only on hard evidence.** The final verdict comes from findings with levels
   PASS / INFO / WARN / FAIL. Only a FAIL makes a certificate Fake.
2. **Never Fake because a website was unavailable.** Outages, timeouts, login pages and unknown
   formats become Needs review.
3. **Unvalidated platforms can't accuse.** A platform has a `validated` flag (Udemy=True,
   Coursera/NPTEL=False). An unvalidated platform's "not found" becomes a warning. Coursera
   mismatches parsed from its web page are downgraded from FAIL to WARN.
4. **Explainable.** Every result carries plain-language evidence. Technical details (hashes,
   issuer response, similarity scores) sit in a collapsed "Advanced details" section.
5. **The teacher decides.** The teacher's decision overrides the automatic one in reports. Rechecks
   never erase decisions, and finalize locks them.
6. **Only contact official hosts.** The server never opens a student-supplied unknown website,
   which also protects against SSRF.
7. **Local and private.** Data stays in the `data/` folder on the teacher's computer.

---

## 5. Architecture overview

```
                 ┌──────────────────────────── Teacher's Windows laptop ───────────────────────────┐
 Browser ──HTTP──►  Waitress (WSGI server, 127.0.0.1:8000; optional LAN mode)                      │
 (teacher,       │    │                                                                            │
  colleagues     │  Flask app (create_app)                                                         │
  on LAN)        │    ├─ auth.py    login, setup token, roles, lockout, audit log                   │
                 │    ├─ admin.py   first-run wizard, settings, backup/restore, demo data           │
                 │    ├─ web.py     dashboard, batches, review screen, duplicates, downloads        │
                 │    │                  │ submit()                                                 │
                 │    │                  ▼                                                          │
                 │  JobService (jobs.py) ── stores files ─► LocalStorage (data/uploads/<job>/)     │
                 │    │   writes job + items (state=pending) ─► SQLite (data/certverify.db, WAL)   │
                 │    ▼                                                                            │
                 │  Worker thread ── claims job with a lease ── ThreadPoolExecutor (4 threads)     │
                 │    │                                                                            │
                 │    ▼  for each pending item                                                     │
                 │  engine.verify()                                                                │
                 │    ├─ extract.py  PDF text/links/metadata (pypdf), render (pypdfium2),          │
                 │    │              OCR (Tesseract subprocess), QR (OpenCV), hashes               │
                 │    ├─ links.py    classify links: official / look-alike / shortener / cloud     │
                 │    ├─ platforms/  udemy.py, nptel.py, coursera.py  ──► net.Fetcher (allowlist)  │──HTTPS──► Udemy S3 store
                 │    ├─ names.py    tolerant name matching (RapidFuzz)                            │           nptel.ac.in
                 │    └─ decide()    PASS/INFO/WARN/FAIL ─► GENUINE / FAKE / REVIEW                │           coursera.org
                 │    ▼                                                                            │
                 │  finalize_batch()  duplicates (same ID / same file / visually identical)        │
                 │    ▼                                                                            │
                 │  results JSON in items table ─► review UI ─► reports.py (Excel + PDF)           │
                 └──────────────────────────────────────────────────────────────────────────────────┘
```

**Module map** (about 5,900 lines of Python):

| File | Responsibility |
|---|---|
| `run.py` | Launcher. Commands: `serve` (default), `stop`, `check`, `create-admin`, `worker`. Opens the browser, detects an already-running instance, LAN mode. |
| `certverify/__init__.py` | `create_app()` factory: config, logging, DB, storage, fetcher, JobService, Worker thread, CSRF, blueprints, startup retention. |
| `config.py` | Settings from environment / `.env` with safe local defaults; generates the secret key once. |
| `db.py` | SQLAlchemy Core schema (version 3) with auto-migration, and all queries. |
| `storage.py` | `Storage` interface plus a local-folder backend; designed so S3/MinIO could be added. |
| `jobs.py` | DB-backed job queue, worker, lease heartbeat, crash recovery, retention, duplicates finalization. |
| `engine.py` | The decision pipeline (about 750 lines): `verify()`, `decide()`, `visual_compare()`, `finalize_batch()`. |
| `extract.py` | Reads PDFs and images: text layer, links, metadata, rendering, OCR, QR, dHash. |
| `links.py` | Registry of 15 platforms; link classification; fake-site detection. |
| `net.py` | Outbound HTTP with a host allowlist, size limit, redirect limit, retries. |
| `platforms/udemy.py` | Udemy ID extraction (including OCR error correction) and lookup in Udemy's official S3 certificate store. |
| `platforms/nptel.py` | NPTEL roll/course code parsing; fetches only the certificate's own official link; rate limit and cache. |
| `platforms/coursera.py` | Coursera verify page parsing (meta tags). |
| `names.py` | Name comparison tolerant of initials, order and OCR noise. |
| `batch.py` | Parses Forms sheets (auto-detects columns); collects files from multi-upload or ZIP (zip-bomb limits). |
| `reports.py` | Excel sheet (openpyxl), summary PDF and per-student PDF (reportlab), previews. |
| `auth.py` | Accounts, sessions, setup token, lockout, IP throttling, staff admin, audit log. |
| `admin.py` | Wizard, settings, logo, backup/restore pages, demo load/delete. |
| `backup.py` | Builds and validates backup ZIPs; restores safely. |
| `demo.py` | Generates 12 synthetic certificates and an offline fake issuer (`DemoFetcher`). |
| `settings.py` | Institution/branding/retention settings, logo validation. |
| `web.py` | All teacher pages and downloads; security headers. |
| Templates (21) and `static/app.js`, `app.css` | Server-rendered HTML with small vanilla JS (live progress, filters, keyboard shortcuts). No front-end framework. |

---

## 6. Technology stack and why

| Layer | Choice | Why (and the alternative rejected) |
|---|---|---|
| Language | Python 3.12+ | Best free ecosystem for PDF, OCR, image processing and spreadsheets. |
| Web framework | Flask 3 + Flask-WTF (CSRF) | Small and explicit. Django would bring more than needed (ORM, admin) for a single-machine tool. |
| WSGI server | **Waitress** | Pure Python and works on Windows. Gunicorn doesn't run on Windows (kept optional for Linux). |
| Database | **SQLite** via **SQLAlchemy Core** | Zero install, a single file, easy to back up. WAL mode allows concurrent reads during writes. SQLAlchemy Core (not the ORM) keeps SQL explicit and makes PostgreSQL a config change (`DATABASE_URL`). |
| Job queue | **Database table + worker thread** | No Redis/Celery to install on a teacher's laptop. A lease mechanism gives crash recovery. |
| OCR | **Tesseract** (local subprocess) | Free and offline. Cloud OCR (Google Vision, AWS Textract) costs money and sends student data out. |
| PDF | pypdf (text/links/metadata) + pypdfium2 (render to image) | pypdf reads structure; PDFium renders accurately for OCR and visual comparison. |
| Image / QR | OpenCV (`QRCodeDetector`, diff, contours), Pillow, NumPy | Free; a QR decoder is built in. |
| Fuzzy matching | RapidFuzz | Fast token-based string similarity for names and courses. |
| Reports | openpyxl (Excel), reportlab (PDF), csv | Free; produce colour-coded, filterable Excel and printable PDFs. |
| HTTP | requests + urllib3 Retry | Allowlist and limits wrapped in `net.Fetcher`. |
| Front end | Jinja templates + vanilla JS + CSS | No build step and nothing to install; a strict CSP is possible (`script-src 'self'`). |
| Packaging | `.bat` scripts + venv; optional Docker | A non-technical teacher can double-click. Docker Desktop is unrealistic for teachers. |
| CI | GitHub Actions: ruff + pytest (offline tests) | Free. |
| Lint | ruff | Fast, one tool. |

---

## 7. End-to-end data flow

### 7.1 Installation (Windows)
1. The teacher installs Python and Tesseract (both free), downloads the project ZIP and
   double-clicks `setup_windows.bat`.
2. The script:
   * finds Python 3.12+ (`py -3.13/-3.12/-3.14`, then `python`)
   * creates a `.venv`
   * installs `requirements.txt`
   * runs `run.py check` (Python version, packages, Tesseract, data folder, port)
   * creates a desktop shortcut "Start Certificate Verifier" through PowerShell `WScript.Shell`
   * offers to start now

### 7.2 Startup (`start.bat` → `run.py serve`)
1. `run.py` checks whether the app is already running. It calls `/healthz` and expects
   `app == "certverify"`. If the app is running, it just opens the browser.
2. It checks that the port is free and writes `data/server.pid` (used by `stop.bat` / `run.py stop`).
3. `create_app()`:
   * loads config and creates the `data/` folders
   * generates `data/secret_key` once
   * sets up rotating logs in `data/logs/app.log`
   * `Database.prepare()` creates tables or migrates older schemas with `ALTER TABLE ADD COLUMN`
     (schema version 3)
   * applies retention once
   * starts the background **Worker** thread
   * registers blueprints and CSRF
4. Waitress serves on `127.0.0.1:8000` by default (only this computer). With `--lan`
   (`start_lan.bat`) it binds to all interfaces and prints the LAN URL with a "trusted network
   only" warning.
5. A helper thread waits until the server answers, then opens the browser.
   * **First run** (no users): it opens `/setup?token=…`. The one-time token is stored in
     `data/setup_token.txt`, compared with `hmac.compare_digest`, and deleted after use.
6. The **first-run wizard** asks for:
   * the admin account
   * institution name
   * logo: re-encoded to PNG, ≤2 MB, stored in `data/branding/logo.png`
   * department
   * academic year
   * retention

   Then it shows the dashboard.

### 7.3 Submitting a batch (`/batches/new`)
The teacher provides any mix of three inputs, all handled by `_collect_uploads` in `web.py`:
1. **Responses sheet** (`.csv` / `.xlsx`). `batch.parse_sheet` reads the rows and auto-detects
   the columns by header keywords: name, roll number (`roll`, `register`, `usn`, `enrollment`…),
   e-mail, course, and the column(s) containing links. Up to 2,000 rows.
2. **Files**: many PDFs/images, or ZIPs. `batch.collect_files` unpacks ZIPs and enforces:
   * a maximum file count
   * a maximum total unzipped size and compression ratio (zip-bomb protection)
   * supported extensions only
   * Windows backslash paths in ZIP names handled

   A student name is guessed from Google Forms file names (`Certificate - Student Name.pdf`) and
   flagged `name_from_filename=True` (a hint only).
3. **Pasted lines** such as `Student Name, https://link`.

Each becomes a `Submission` (`models.py`) with these fields: `student_name`, `student_email`,
`roll_number`, `claimed_course`, `link`, `file_name`, `file_bytes`, `name_from_filename`, `source`
(for example "Row 7" or the file name).

`JobService.submit(...)` then:
* creates a **job** row (title, class/section, phase `draft` or `active`, `is_demo`)
* stores each file through `LocalStorage` at `data/uploads/<job_id>/…`
* inserts one **item** row per submission with `state = pending`

"Save as draft" keeps the job out of the worker's reach so files can be added later
(`/jobs/<id>/add`). "Start" (`/jobs/<id>/start`) makes it claimable.

### 7.4 Processing (worker)
1. The `Worker` thread polls every 3 s. `db.claim_job(worker_id, LEASE_SECONDS=45)` atomically
   takes the oldest queued job whose lease is free or expired. Draft jobs are never claimed.
2. A heartbeat thread renews the lease while processing. If the app crashes, the lease expires and
   the job is resumed after restart, carrying on from the remaining `pending` items. This was
   tested by killing the server with `kill -9` at 2 of 12; it resumed and finished.
3. `_process(job_id)` runs pending items in a `ThreadPoolExecutor` (default 4 threads). For each
   item it:
   * loads the file bytes from storage and rebuilds the `Submission`
   * calls `engine.verify(sub, ctx, index, artifacts)` (Section 8)
   * saves the official image (if fetched) for the side-by-side view
   * stores `base_result` (JSON), `auto_status`, `file_sha256`, `image_hash`, `checked_at`, and
     sets `state = done`
4. When all items are done, `_finalize(job_id)` runs batch-level checks: `engine.finalize_batch`
   for duplicates (Section 12). It passes history from earlier batches (`registry` table) and a
   pixel-level `images_match` function. Then it writes the final `result` JSON and registers each
   item's fingerprints (platform, cert ID, sha256, dHash) in the `registry` table for future
   batches.
5. The batch page polls `/api/jobs/<id>` (JSON) every few seconds and updates progress, counts and
   the status chip live.

### 7.5 Review → finalize → reports
1. The batch status becomes **Needs Review** if anything is pending review, otherwise
   **Completed**-ready.
2. The teacher works through items: the review screen, or the "Review pending" queue across
   batches. The teacher can:
   * confirm Genuine or Fake (keys G/F)
   * keep Needs Review (R)
   * check again (C)
   * move with P/N

   Overriding an automatic Genuine/Fake needs a note of at least 10 characters. Each decision
   records who and when, and goes to the audit log.
3. **Finalize** sets `phase = finalized`, `finalized_at` and `finalized_by`. If items are still
   pending, it asks for an explicit "finalize anyway" checkbox. Reviews and rechecks are then
   locked until **Reopen**.
4. Downloads: one Excel sheet and one summary PDF per batch (PROVISIONAL until finalized,
   then FINAL), plus a per-student PDF on each student's page.
5. Retention later deletes the certificate files but **keeps** results, hashes and decisions.

### 7.6 A single check (`/single`)
The same pipeline with one submission (link and/or file, optional name and roll number). It
creates a one-item job, so it reuses the queue, the review screen and reports.

---

## 8. The verification pipeline in detail
File: `engine.py`, function `_verify`. Each step **adds findings**; `decide()` turns them into a
verdict.

**Step 0: Result skeleton.** A `Result` is created with student info. Any exception inside
`_verify` is caught: it is logged and turned into a WARN "INTERNAL" finding. One bad certificate
never breaks the batch.

**Step 1: Collect links.** Links come from the submitted link field (split on whitespace and
commas).
* If the submitted link is a **Google Drive / OneDrive** file and no file was uploaded, the file
  is downloaded from there. It must be shared publicly.

**Step 2: Extract the file** (`extract.extract`):
* **PDF** (`_read_pdf`, up to 3 pages):
  * pypdf reads the **text layer**, **link annotations** and **metadata** (Producer/Creator)
  * pypdfium2 renders page images (under a global `PDFIUM_LOCK`, because PDFium is not
    thread-safe)
  * if the text layer is small, the page is OCR'd
* **Image**: Pillow loads it with EXIF orientation fixed and a `MAX_IMAGE_PIXELS` = 60 MP limit
  against decompression bombs, then converts it to OpenCV format.
* **OCR**: Tesseract runs as a subprocess on the image scaled to 2,000 px wide, with two passes:
  `--psm 4` (single column) and `--psm 11` (sparse text).
  * Safety settings: `OMP_THREAD_LIMIT=1`, a semaphore limiting concurrent OCR to the CPU count,
    a 90 s timeout, and `CREATE_NO_WINDOW` on Windows so no console windows flash.
* **QR codes**: OpenCV `QRCodeDetector` on the rendered image. URLs found in QR codes are tagged
  `where="QR code"`.
* URLs in text are extracted too.
* **Fingerprints**: SHA-256 of the file bytes, and a 64-bit-per-row **dHash** (a 16×16 difference
  hash, 64 hex characters) of the first page.
* Technical info is recorded: text source ("PDF text layer" / "OCR" / "none") and QR targets.

**Step 3: Metadata check.** If Producer/Creator/Software mentions an editing tool (Canva,
Photoshop, Word, iLovePDF, etc.), it adds WARN `EDITED_WITH`.

**Step 4: Platform from text.** Keywords in the text (e.g. "Udemy", "NPTEL", "Coursera") give a
*claimed* platform.

**Step 5: Classify every link** (`_classify_links`, Section 10):
* look-alike site → **FAIL** `FAKE_SITE`
* unknown site offered as the proof link (submitted link or QR code) while the certificate claims
  to be from a known platform → **FAIL** `FAKE_SITE`
* unknown site elsewhere in the PDF → WARN
* official link → becomes a **candidate** (platform + certificate ID + URL + where found)
* shortener → redirects followed hop by hop with HEAD/GET, only through allowlisted hosts; the
  final URL is then classified

**Step 6: Udemy ID fallbacks.**
* A `UC-…` ID printed in the PDF text layer becomes a candidate.
* If there is no exact ID, the Udemy ID is read by **OCR** from the image (header region plus full
  text). OCR confusions are corrected (`i/l/I/|→1`, `o/O→0`, `s→5`…). The best 3 readings, plus
  "ambiguous variants" (c↔e, 1↔f, 8↔6…), are tried against Udemy's store with an `exists` check.
  The first that exists wins.
* If none exists but at least 3 independent readings agree, the ID is treated as consistently read.
  Otherwise it is marked as an OCR reading, which can only produce a warning.

**Step 7: Choose the platform**: from the candidates (preferring ones with an ID), or else from
the text.
* A Udemy PDF with more than 40 characters of text layer gets WARN `TEXT_LAYER` (genuine Udemy
  PDFs are image-only).

**Step 8: Branch.**
* **NPTEL** → `_verify_nptel` (Section 9.2).
* **No platform** → WARN `NO_LINK` ("ask the student for the official link").
* **Platform without ID**:
  * Udemy/Coursera → WARN `NO_ID`
  * other platforms → WARN `MANUAL_PLATFORM` (official site; confirm by hand)
* **Several different exact IDs** → WARN `ID_CONFLICT`.

**Step 9: Issuer lookup** (cached per batch in `Context`):
* `NOT_FOUND` on an **unvalidated** platform → WARN `NOT_FOUND_UNVALIDATED`
* `NOT_FOUND` with an exact ID on a validated platform → **FAIL** `NOT_FOUND`; with an OCR ID →
  WARN `NOT_FOUND_OCR`
* `UNAVAILABLE` (timeout, 5xx, blocked) → WARN `UNAVAILABLE`; for Coursera, also WARN
  `UNVALIDATED` with the required message
* `FOUND` → keep the official image for the review screen, then compare (Step 10)

**Step 10: Compare with the official record** (`_compare_with_official`):
1. PASS `OFFICIAL_FOUND` ("Udemy confirms this certificate exists, issued to X for Y on Z"). If the
   official name couldn't be read → WARN `OFFICIAL_NAME_UNREAD`.
2. **File content** (`_compare_file_content`):
   * **Name**: best-line similarity of the official name in the uploaded text.
     * ≥85, or the name on the certificate matches → PASS `NAME_ON_CERT`
     * clear mismatch → **FAIL** `NAME_EDITED`
     * otherwise WARN `NAME_UNCLEAR`
     * the similarity is saved as `name_similarity`
   * **Course**:
     * ≥80 → PASS `COURSE_ON_CERT`
     * token ratio <60 → **FAIL** `COURSE_EDITED`
     * else WARN
   * **Visual**: `visual_compare(official_image, upload)` (see below).
     * identical → PASS `VISUAL_MATCH`
     * different → WARN `VISUAL_DIFF` naming regions such as "student name area" or "course title
       area"
   * **Same file**: for Udemy PDFs, the official PDF is downloaded and SHA-256 compared. If equal →
     PASS `SAME_FILE`.
3. **Owner** (`_check_owner`): the student's name from the form vs the official name.
   * MATCH → PASS `OWNER_MATCH`
   * PARTIAL → WARN
   * MISMATCH → **FAIL** `OWNER_MISMATCH`, but only WARN `OWNER_MISMATCH_FILENAME` if the name came
     from a file name
   * no student name → INFO
4. **Claimed course** from the form vs the official course → WARN `COURSE_CLAIM` if very different.

**Step 11: Unvalidated policy** (Coursera): parsed FAILs (`OWNER_MISMATCH`, `NAME_EDITED`,
`COURSE_EDITED`) are downgraded to WARN, and WARN `UNVALIDATED` is added.

**`visual_compare` algorithm:**
1. If the aspect ratios differ by more than 0.03 → "not_comparable".
2. Resize both to 1,200 px wide, convert to grayscale, Gaussian blur 5×5.
3. Absolute difference, threshold at 60, then a morphological open (3×3) to remove noise.
4. Changed-pixel ratio:
   * <0.2% → identical
   * >25% → not comparable (shifted or re-rendered)
   * otherwise, find contours larger than 150 px² and map each one's vertical position to a named
     region of that platform's template

**`decide(r)`:**
* **confirmed** means PASS `OFFICIAL_FOUND` **and** (PASS `NAME_ON_CERT` **or** PASS `SAME_FILE`
  **or** no file was uploaded). If confirmed, "soft" warnings (`EDITED_WITH`, `TEXT_LAYER`,
  `VISUAL_DIFF`, `ID_MISMATCH`, `UNKNOWN_LINK`) are downgraded to INFO, because the issuer's own
  record outweighs them.
* Any FAIL → **FAKE**; the summary is the first FAIL message.
* Confirmed and no WARN → **GENUINE** ("Confirmed by Udemy: issued to X for 'Y'").
* Otherwise → **REVIEW**; the summary is the first warning.

---

## 9. Platform by platform

### 9.1 Udemy (validated: tested live)
* **ID format**: `UC-` followed by a UUID.
* **Official store**: Udemy publishes each certificate at
  `https://udemy-certificate.s3.amazonaws.com/image/<id>.jpg` and `.../pdf/<id>.pdf`. A real ID
  returns the file; an invented ID returns 403/404. No API key is needed.
* **Lookup** fetches the official image and OCRs it (`_read_official`) to get the name, course and
  date. The official image is also used for the visual diff and the side-by-side view.
* **ID reading by OCR** with error correction and variants (Section 8, Step 6).
* **Genuine Udemy PDFs are image-only.** A text layer suggests a re-created certificate.
* **Live test**: `tests/test_online.py` looks up an ID against the real store. It passed in the
  final run.

### 9.2 NPTEL / SWAYAM (built; mocked tests only)
* **What an NPTEL certificate offers:**
  * a printed roll number, e.g. `NPTEL23CS01S1234567`, matched by the regex
    `NPTEL\d{2}[A-Z]{2,4}\d{1,4}S\d{5,14}`
  * a course code, e.g. `noc23-cs01`
  * a consolidated score
  * a period ("Jul-Oct 2023")
  * usually a **QR code or link** to the certificate on NPTEL's servers
* **Internal consistency**: the year and course in the roll number are checked against the course
  code.
* **Official check**: fetch **only the certificate-specific link** (QR or printed link) on
  `*.nptel.ac.in` or `swayam.gov.in`. Generic pages (`/`, `/noc`) are not treated as evidence.
  * Politeness: rate limit 1 request/second, cache 6 hours / 300 entries, 15 s timeout.
* **Evidence counts only if** the response is a PDF/image that looks like an NPTEL certificate, or
  an HTML page containing a roll number.
* **Comparisons:**
  * roll matches → PASS `ROLL_MATCH`
  * roll differs **and** the upload's roll came from an exact PDF text layer → **FAIL**
    `ROLL_EDITED`; if read by OCR → WARN only
  * name compared with the same file-content logic as Udemy; owner checked the same way
  * file hash equal to the official file → PASS `SAME_FILE`
* **Safety:**
  * 404, unavailable or a login page → Needs review
  * no certificate-specific link → WARN `NPTEL_MANUAL`, with help text: scan the QR, or check at
    https://nptel.ac.in/noc
  * no login, captcha or anti-bot measure is ever bypassed
* **Honest status**:
  * `VALIDATED_LIVE = False`
  * the official NPTEL certificate URL format could **not** be verified, because NPTEL was blocked
    from the development environment; research found only an unofficial verifier
  * all tests use mocked responses
  * `tests/fixtures/README.md` explains how to validate with real samples

### 9.3 Coursera (built; not validated)
* Coursera has **no public verification API**. The module fetches the public
  `coursera.org/verify/<ID>` page (also `/account/accomplishments/...`) and reads the `og:` / meta
  tags (title, description, image) to get the name and course.
* A bug was fixed: the meta-tag regex failed on values containing apostrophes (e.g. "O'Brien")
  and on single- vs double-quoted attributes.
* **Policy**: because it isn't validated, Coursera **never produces Fake automatically**.
  * not found → WARN
  * parsed mismatches → WARN
  * unreachable → WARN + the message: *"Coursera verification currently requires manual review
    when the official page cannot be checked automatically."*
  * this message is shown in the Result card, not hidden in Advanced details; a test enforces it

### 9.4 Other platforms (15 registered in `links.py`)
LinkedIn Learning, Credly (IBM/AWS/Cisco/Google badges), Microsoft Learn, edX, HackerRank,
Simplilearn, Great Learning, Infosys Springboard, Google, AWS Skill Builder, freeCodeCamp, and
others.
* What the app does: **fake-site detection**, plus WARN `MANUAL_PLATFORM` with a one-click official
  link for the teacher to confirm the name.
* Adding a platform: add a `Platform(key, name, domains, brands, id_patterns, auto_verify,
  validated)` entry.

---

## 10. Fake-site and link detection
`links.classify(url)` returns one of OFFICIAL, LOOKALIKE, SHORTENER, CLOUD_FILE, UNKNOWN or
INVALID. The order of checks:
1. Normalize (strip trailing punctuation, add a scheme), then parse. No host or no dot → INVALID.
2. **Raw IP address** → LOOKALIKE ("not an official certificate site").
3. **Punycode** (`xn--`, e.g. Cyrillic "о" in "cоursera") → LOOKALIKE.
4. Host equals or is a subdomain of an official domain → **OFFICIAL**, and the certificate ID is
   extracted with the platform's regexes.
5. Known **shortener** (bit.ly, tinyurl, t.ly, rb.gy, cutt.ly, is.gd, …) → SHORTENER (followed
   later).
6. Google Drive / OneDrive → CLOUD_FILE.
7. A **brand name inside a non-official host** (`udemy-certificate-verify.in`, digits 0/1 are
   read as o/l and host parts are fuzzy-matched (ratio ≥ 80), so `c0ursera` and `udemmy` are caught) → LOOKALIKE.
8. A **brand or Udemy ID pattern in the path** of a non-official host → LOOKALIKE ("claims to show
   a Udemy certificate but is hosted on …").
9. Otherwise UNKNOWN. Words like "verify" or "certificate" in the host give a clearer message.

**SSRF protection (`net.py`)**: the server only fetches hosts in `FETCH_ALLOWLIST`: the issuers'
domains, the Udemy S3 bucket, nptel.ac.in, swayam.gov.in, coursera.org, Google Drive and the
shorteners.
* Redirects are followed manually (at most 5), and **each hop is re-checked** against the
  allowlist.
* Responses are streamed with a 25 MB cap and a 15 s timeout.
* A student-supplied fake domain is **never fetched**: being on a non-official domain is already
  the evidence, and fetching it could let an attacker make the server hit internal addresses.

---

## 11. Name matching
File: `names.py`. Indian names appear in many forms: "R. Deekshitha", "Deekshitha Ramesh",
"DEEKSHITHA R". A plain string compare would accuse genuine students.

* **normalize**:
  * Unicode NFKD, removing accents
  * lowercase, punctuation removed
  * honorifics removed (Mr, Mrs, Dr, Prof, Shri, Smt, Kumari…)
* **compare_names(a, b)** returns MATCH / PARTIAL / MISMATCH / UNKNOWN:
  * identical, or `token_sort_ratio` ≥ 92 → MATCH (order-insensitive)
  * every token of the shorter name is "covered" by the longer one (an initial covers a word with
    the same first letter; fuzzy match for OCR noise):
    * MATCH if there are at least 2 full words, or a short name against at most 3 tokens
    * otherwise PARTIAL
  * `token_set_ratio` ≥ 80, or any meaningful token shared → PARTIAL
  * else MISMATCH
* **Conservative by design**: only a clear mismatch is a mismatch, and only a mismatch on a
  form-supplied name can produce FAIL.
* **best_line_similarity(needle, text)**: how well a name or course appears in OCR text, robust to
  line splits. Used for "is the official name printed on the upload?"

---

## 12. Duplicate detection
File: `engine.finalize_batch`. Runs after all items in a batch are checked.

**Two certificates are "the same"** if any of these holds:
1. **Same certificate ID** on the same platform
2. **Identical file**: SHA-256 equal
3. **Visually identical**: dHash Hamming distance ≤ 12 **and** a pixel-level `visual_compare`
   says "identical"
   * the files are loaded from storage by `JobService._images_match`
   * this rule is skipped if the two have conflicting IDs

**Why the pixel confirmation:** dHash alone couldn't tell apart two *different students'*
certificates from the same template. They differed by only about 6 bits, the same as one
certificate saved as PDF vs JPG. A close hash is therefore only a candidate, confirmed by pixels.

**Scope**: within the batch **and** across earlier batches. The `registry` table stores platform,
cert ID, student, job, idx, sha256 and dHash for every finalized item.

**Categories** (decided by comparing the student names on the matching submissions):

| Category | When | Finding |
|---|---|---|
| **Duplicate submission** | All matches are the same person | INFO (harmless: double upload) |
| **Possible shared certificate** | A match is a different person | WARN → Needs review. INFO if the issuer confirmed this student owns it. |
| **Needs review** | A name is missing, so it can't be decided | WARN (INFO if the owner is confirmed) |

* The code is `DUPLICATE` within the batch, or `SEEN_BEFORE` if the match is only in earlier
  batches.
* All match reasons are listed ("same certificate ID, identical file").
* **A duplicate alone never makes something Fake.** Fake comes only from the ownership check, when
  the issuer names a different student.
* `Result.duplicates` holds `[{category, reason, submissions:[{job_id, idx, student_name, source,
  batch, at, this, first}]}]`. This powers the duplicates table and the cross-batch Duplicates
  page.

---

## 13. Teacher workflow

**Batch states.** In the DB, `phase` is draft / active / finalized. `display_status()` turns phase
plus item counts into what the teacher sees:

| Display | Meaning |
|---|---|
| **Draft** | Saved and editable; the worker never picks it up |
| **Processing** | Items still pending in the queue |
| **Needs Review** | Checked; some items await a teacher decision |
| **Completed** | Finalized |
| Failed | Job error |

**Never lose decisions:**
* "Check again" (per item or per batch) re-runs the automatic check but **keeps** `review_status`
  and the note.
* Finalize locks decisions and rechecks. Reopen is explicit.
* Deleting asks for confirmation on a separate page (`what=files` or `all`, plus a `confirm`
  field).
* Retention deletes files only, never decisions.

**Review screen** (`item.html`):
* Header: verdict banner with the summary.
* Two panels: the student's upload (preview PNG) and the official copy, side by side.
* Three evidence cards:
  * official record (name, course, ID, date)
  * student submission (expected name, roll number, name on certificate, ID submitted)
  * result, with the key warning/failure reasons listed
* Comparison table, with differing words highlighted using `<mark>` (`diff_words`).
* Duplicates table, if any.
* Decision form: note, Confirm Genuine (G), Confirm Fake (F), Keep Needs Review (R), Check again
  (C), Previous (P) / Next (N), and "then open the next pending certificate". Shortcuts are
  ignored while typing in a text box.
* **Advanced details** (collapsed):
  * file SHA-256, dHash, QR targets
  * text source
  * issuer response (status/detail/URL/kind)
  * name similarity, visual comparison
  * NPTEL course code and score
  * the complete list of findings with codes

**Other pages:**
* Dashboard: counts, pending reviews, recent batches, demo load/delete.
* Batches history.
* "Review pending" queue across batches.
* Duplicates page.
* Admin: staff accounts, activity log, settings, backup & restore.

**Roles:**
* **Admin**: sees all batches; manages staff, settings, backup/restore and demo data.
* **Staff**: sees only their own batches. This is enforced on the server.

**Demo mode.** "Load demo batch" generates 12 **synthetic** certificates with reportlab, each with a
red "SYNTHETIC DEMO – NOT A REAL CERTIFICATE" banner. It uses an offline `DemoFetcher`, so no
network is needed. Each row has a known expected result:
* Udemy genuine
* name edited
* fake site
* Credly manual
* someone else's certificate
* duplicate genuine
* NPTEL genuine
* NPTEL roll edited
* Coursera needs review
* invented ID
* filename-only identity
* no link

"Delete all demo data" removes only `is_demo` jobs.

---

## 14. Reports and the verification package
**Current version (simplified after teacher feedback):** a batch has exactly **two downloads**.
* **Excel sheet** (openpyxl):
  * tab *Students*: one row per student, sorted by USN: USN, name, email, platform, course,
    certificate ID, colour-coded **Status**, reason, decided by (Automatic or the teacher), link
  * tab *Summary*: institution, batch, totals, what each status means, and **PROVISIONAL** or **FINAL**
  * autofilter, frozen header, formula-injection protection on student text
* **Summary PDF** (reportlab): BNMIT header and logo, totals boxes, one line per student, a legend
  and a *Verified by / Signature / Date* line.
* **Per-student PDF** stays on each student's page: every check made, for disputes.
* *Removed:* the CSV, the wide landscape PDF and the ZIP "verification package". Teachers said there
  were too many files; the two files above carry what they actually use.
  (Interview point: I removed features based on user feedback, not only added them.)
* Unicode names survive all formats (tested).

---

## 15. Data model
SQLite file `data/certverify.db`, WAL mode, schema version 3, auto-migrated.

| Table | Key columns | Purpose |
|---|---|---|
| `meta` | key, value | Schema version etc. |
| `users` | id, email (unique), name, password_hash (scrypt), role (admin/staff), is_active, **session_version**, failed_logins, locked_until, created_at, last_login_at | Accounts |
| `jobs` | id, created_at, created_by, kind, title, status, total, notes, error, **lease_owner, lease_until**, finished_at, **phase**, class_section, is_demo, finalized_at, finalized_by, files_deleted_at | Batches; the queue |
| `items` | (job_id, idx) PK, **state** (pending/done), source, student_name, email, roll_number, claimed_course, link, file_name, file_key, official_image_key, name_from_filename, auto_status, **base_result**, **result** (JSON), **review_status**, review_note, reviewed_by, reviewed_at, checked_at, file_sha256, image_hash | One certificate each |
| `registry` | platform, cert_id, student_name, job_id, idx, source, created_at, file_sha256, image_hash | Fingerprints for cross-batch duplicates |
| `settings` | key, value | Institution, department, year, retention… |
| `audit_log` | at, user_id, user_email, action, detail, ip | Who did what |

* `base_result` is the per-item verdict. `result` is the verdict after batch-level duplicate
  checks. Keeping both lets the batch-level step be re-run cleanly after a recheck.
* `Result.from_dict` ignores unknown keys, so older stored JSON still loads after upgrades.

**Files** (`data/`):
* `uploads/<job_id>/…`: certificates and official copies
* `branding/logo.png`
* `backups/before-restore-*.zip`
* `logs/app.log`: rotating; batch IDs and counts, no certificate contents
* `secret_key`, `setup_token.txt`, `server.pid`

---

## 16. Background jobs, concurrency and crash recovery
* **Queue = database.** A job is claimable when it is not a draft, not finished, and its lease is
  empty or expired. `claim_job` sets `lease_owner` and `lease_until` atomically.
* **Lease of 45 s**, renewed by a heartbeat thread. A crash means the lease expires and another or
  restarted worker resumes the job. Only `pending` items are processed, so finished work is never
  redone. Verified by `kill -9` at 2/12: it restarted and finished 12/12 in about 51 s.
* **Parallelism**: a `ThreadPoolExecutor` with `WORKER_THREADS` (default 4) per job.
* **Separate worker process option**: `python run.py worker`. Several workers can share the DB
  because of leases.
* **Hourly retention** runs inside the worker loop.
* **Thread-safety fixes:**
  * **PDFium is not thread-safe.** Concurrent rendering caused a native crash ("corrupted
    double-linked list") that hung the demo batch. Fix: a global `PDFIUM_LOCK` (RLock) around
    every pypdfium2 use (reading, first-page image, previews). Three parallel runs were then
    stable.
  * **Tesseract**: a bounded semaphore (CPU count) and `OMP_THREAD_LIMIT=1` prevent CPU
    oversubscription.
  * The NPTEL rate limiter and cache are protected by locks.
* **SQLite WAL**: readers (the web UI) don't block the writer (the worker).

---

## 17. Security and privacy
* **Accounts**:
  * scrypt password hashing (Werkzeug), salted
  * password rules
  * lockout for 15 minutes after 5 failures
  * per-IP throttle: 20 failures per 15 minutes
  * constant-time comparisons, and a dummy hash check for unknown e-mails so timing doesn't
    reveal which accounts exist
* **Sessions**:
  * signed cookies: HttpOnly, SameSite=Lax, 12 h lifetime, Secure when on HTTPS
  * `session_version`: changing a password or deactivating a user signs out all their sessions
* **First admin**: a one-time setup token from the console/browser, or `run.py create-admin`. The
  token is deleted after use.
* **CSRF**: Flask-WTF on every form.
* **Authorization**: `admin_required` decorator; staff limited to their own batches; checked
  server-side.
* **Security headers**:
  * strict CSP (`default-src 'self'`, no inline scripts, `frame-ancestors 'none'`,
    `form-action 'self'`)
  * `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`
  * restrictive Permissions-Policy
  * HSTS optional
* **Safe redirects**: the `next` parameter is validated, so there is no open redirect.
* **Upload safety**:
  * extension allowlist and size limits (100 MB, 500 files)
  * ZIP-bomb limits (count, total size, ratio)
  * Pillow pixel limit
  * the logo is re-encoded to PNG
  * file names never used as paths: storage keys are generated
* **SSRF**: the outbound host allowlist, re-checked on every redirect hop (Section 10).
* **Privacy**:
  * everything stays local
  * `.gitignore` excludes data, DBs, logs, `.env`, spreadsheets, ZIPs, reports and real fixtures
  * tests use synthetic data
  * logs have no certificate contents
  * LAN mode prints a trusted-network warning
  * the default bind is 127.0.0.1
  * no public deployment
* **Known gap**: the GitHub repo is **public**, and an old commit contains real Udemy IDs in its
  history. The recommendation is to make the repo private (free).

---

## 18. Retention, backup and restore
**Retention setting**, chosen in the wizard or in Settings:
* on finalize
* 7, 30 or **90 days** (the default)
* keep

What it does:
* deletes only certificate files and official images
* keeps results, hashes and decisions, so reports still work
* sets `files_deleted_at`
* runs at startup and hourly
* `KEEP_UPLOADED_FILES=false` deletes files immediately after checking

**Backup** (`backup.py`):
1. A consistent DB snapshot via SQLite's **backup API** into memory, then `serialize()`. This works
   while the app is running; no file copy of a live DB.
2. Bug fix: the serialized bytes kept the **WAL flag** in the header (bytes 18–19 = 2,2). A restored
   DB then failed to open ("database could not be opened"). `_rollback_header` sets them to 1,1
   (rollback-journal mode).
3. The ZIP is built in memory: `certverify.db`, the logo, optionally uploads, and
   **`manifest.json`** with app name, format version and **SHA-256 of every file**.

**Restore validation**, done before anything is touched:
* only allowed file names, size limits and compression-ratio limits
* the manifest's app and format match
* every hash matches
* `sqlite3.deserialize` works and `PRAGMA integrity_check` returns "ok"
* the required tables exist
* the schema version is supported (2–3)
* at least one **active admin** exists, so you can't lock yourself out

Then:
* a safety backup of the current data is written to `data/backups/before-restore-<time>.zip`
* the data is copied into the live DB through the backup API (not file replacement, which is
  safer on Windows file locking)
* engine dispose, `prepare()` (migrations), restore the logo and uploads
* the session is cleared

Restore is refused while jobs are running. Tests cover a tampered byte, a foreign ZIP, a missing
manifest, and a backup with no admin.

---

## 19. Windows packaging and running locally
| File | What it does |
|---|---|
| `setup_windows.bat` | Find Python 3.12+ → create `.venv` → pip install → `run.py check` → desktop shortcut → offer to start |
| `start.bat` | Runs `.venv\Scripts\python.exe run.py`; the window title says to keep it open; pauses on error |
| `start_lan.bat` | The same with `--lan` |
| `stop.bat` | `run.py stop`: reads `data/server.pid`, `taskkill /T /F` on Windows, SIGTERM on POSIX, removes a stale PID file |

Details that matter on Windows:
* The `.bat` files are **ASCII with CRLF** line endings, enforced by `.gitattributes` and a test.
  Parentheses inside `echo` in `if` blocks were removed because they break cmd parsing.
* Tesseract is auto-detected in `PROGRAMFILES`, `PROGRAMFILES(X86)`, `LOCALAPPDATA\Programs` and
  `LOCALAPPDATA`, or set with `TESSERACT_CMD`.
* `CREATE_NO_WINDOW` stops console windows flashing during OCR.
* `_console_safe` reconfigures stdout with `errors=replace`, so Unicode can't crash the console.
* Port check: `SO_REUSEADDR` only on non-Windows (on Windows it would allow port stealing).

**Status: reviewed, not executed on Windows.** No Windows machine was available. The first real
Windows run is still needed.

Developers can also use `python run.py`, or Docker (`docker compose up`, bound to 127.0.0.1;
the container runs with `--no-browser`).

---

## 20. Testing and verification
**Final run: 116 passed (115 offline + 1 live Udemy). `ruff check .` clean.** CI on GitHub Actions
runs ruff and the offline tests.

| Test file | Tests* | Covers |
|---|---|---|
| `test_engine.py` | 15 | Pipeline end to end on synthetic certificates: genuine, edited name/course, fake site, owner mismatch, text layer, unavailable issuer, decide() |
| `test_links.py` | 5 | Link classification: official, look-alike, punycode, IP, shorteners, brand in path |
| `test_names.py` | 2 (parametrized, many cases) | Initials, order, honorifics, OCR noise, mismatches |
| `test_udemy_ids.py` | 3 | OCR ID cleaning, candidates, ambiguous variants |
| `test_batch.py` | 6 | Forms sheet column detection, ZIP handling, limits, file-name names |
| `test_storage_jobs.py` | 4 | Storage, queue, lease recovery, recheck |
| `test_auth.py` | 6 | Setup token, login, lockout, roles, session invalidation |
| `test_web.py` | 12 | Pages, uploads, review, delete confirmation, downloads, headers |
| `test_workflow.py` | 22 | Wizard, drafts, finalize/lock, recheck keeps decisions, retention, duplicates (same student / shared / cross-batch / PDF vs PNG), demo expectations, backup/restore and tampering, migration, Windows ZIP paths, Unicode reports, the Coursera message visible on the review page |
| `test_nptel_coursera.py` | 13 | NPTEL roll/course parsing, mocked official responses (match, roll edited, 404, login page, unavailable, no link), rate limit/cache, Coursera policy and apostrophe parsing |
| `test_cli.py` | 4 | `run.py check`, `stop` when not running, `.bat` files ASCII + CRLF |
| `test_online.py` | 1 | **Live** Udemy lookup (marker `online`) |

\* Number of test functions; parametrization expands these to 116 test cases.

**Test design:**
* All certificates are **generated synthetically** (reportlab/OpenCV), including QR codes.
* The network is replaced by fake fetchers, so tests are deterministic and offline.
* OCR-dependent tests are skipped if Tesseract is missing.

**Real browser walkthrough** (Playwright, Chromium), with no console errors and no HTTP 5xx:
* setup → wizard with logo → dashboard
* load demo: all 12 results matched expectations
* item pages, reviews, duplicates
* keyboard review; an override without a reason was blocked
* finalize → lock confirmed → package ZIP / class summary / PDF downloads
* new draft from CSV → add ZIP with backslash names + pasted Coursera link → start → Needs Review
* single NPTEL PDF: live NPTEL was blocked by the network → Needs Review (correct behaviour)
* single Udemy lookup live with an invented ID
* backup → bad-file restore rejected → real restore OK
* staff creation; staff can't see the admin's batches; settings

Crash recovery was tested with `kill -9`.

**What was NOT tested live:**
* NPTEL and Coursera: their sites were blocked from the development environment, so only mocked
  tests exist
* Windows execution

Mocked tests are **not** claimed as live verification.

---

## 21. Real bugs found and fixed
These make good STAR stories (Situation, Task, Action, Result).

1. **PDFium native crash under concurrency.**
   * Symptom: the demo batch hung; logs showed "corrupted double-linked list".
   * Cause: pypdfium2 isn't thread-safe and 4 worker threads rendered PDFs at once.
   * Fix: a global re-entrant lock around all PDFium calls.
   * Result: stable across repeated parallel runs.
   * Lesson: native libraries under Python threads need explicit serialization.
2. **Restored backups wouldn't open.**
   * Cause: `serialize()` of a WAL-mode DB keeps WAL flags in the header, and the deserialized
     copy can't open without its `-wal` file.
   * Fix: patch header bytes 18–19 to rollback mode on backup and on restore.
   * Found by the browser walkthrough, not by unit tests. Then a test was added.
3. **Duplicate detection false positives.**
   * Two different students' certificates from the same template had dHash distance about 6, the
     same as a PDF vs JPG of one certificate.
   * Fix: the hash only selects candidates; a pixel-level diff confirms; conflicting IDs exclude a
     match.
4. **Coursera parser broke on apostrophes.** A regex for `content="..."` didn't handle `'` inside
   double quotes or single-quoted attributes. Fixed with separate capture groups.
5. **Only the first duplicate reason was reported.** `match_reasons` now returns all reasons.
6. **NPTEL screen showed the submitted roll number as "official".** Added
   `technical.official_id`, so the official column shows the issuer's value and a different
   submitted ID is highlighted.
7. **Required Coursera message hidden.** It was only inside collapsed Advanced details. Moved the
   key reasons into the Result card, and added a test.
8. **Port falsely "busy".** Caused by TIME_WAIT sockets. `SO_REUSEADDR` on non-Windows.
9. **Windows batch parsing.** Parentheses in `echo` inside `if` blocks break cmd. Removed them, and
   a test enforces ASCII + CRLF.
10. **Backup tamper test did nothing.** It flipped a byte that was already zero. It now XORs a
    middle byte. Lesson: verify that a negative test actually fails without the fix.

---

## 22. Prompt to paste into Claude for mock interviews

```
You are interviewing me for a software engineering role about my project described above
("Certificate Verification System"). Act as a senior engineer interviewer.

Rules:
1. Ask ONE question at a time and wait for my answer.
2. Start with the pitch, then go section by section: problem, architecture, end-to-end data flow,
   verification pipeline, platforms (Udemy/NPTEL/Coursera), fake-link detection, name matching,
   duplicates, workflow, database, background jobs and crash recovery, security, backup/restore,
   Windows packaging, testing, bugs I fixed, limitations, trade-offs, scaling, cost.
3. Mix question types: conceptual ("why SQLite?"), deep-dive ("walk me through what happens when a
   teacher uploads a ZIP"), scenario ("NPTEL is down during a batch: what happens?"), debugging
   ("restored backups fail to open: how would you investigate?"), design ("how would you scale to
   a whole university?"), behavioural (STAR stories from the bugs list), and honesty checks
   ("what is NOT tested?").
4. After each answer: score it 1-10, say what was correct, what was missing or wrong (using the
   report as ground truth), and give a model answer in 3-6 bullet points. Then ask the next question.
5. Increase difficulty gradually. Every 5 questions, give me a short summary of weak areas.
6. If I say "explain", teach me that topic from the report in simple words with an example, then
   continue.
```

---

## 23. Limitations and honest status

| Area | Status |
|---|---|
| Udemy | Working; **tested live** against Udemy's official certificate store |
| NPTEL / SWAYAM | Built with safe policies; **mocked tests only**. Live NPTEL unreachable from the development environment; the official certificate-link format is unconfirmed. Unclear cases are Needs Review. |
| Coursera | Built; **not validated live**. No public API. Never produces Fake automatically; manual-review message shown. |
| Other platforms | Fake-site detection plus a one-click manual check only |
| Windows | Scripts and code paths **reviewed, not executed** on Windows |
| Drive/OneDrive links | Only work when shared publicly; otherwise upload the ZIP |
| Filename-only identity | A hint only; never Fake |
| Scale | Single computer; SQLite handles a department comfortably |
| OCR | Blurry or phone photos may be misread, so they become Needs Review (by design) |
| Repo | Public, with real IDs in old history: make it private |

**Needed from the user to close the gaps:**
* real NPTEL and Coursera certificates, with consent
* a first run on Windows
* making the repository private

---

## 24. Trade-offs and alternatives considered
* **Local app vs cloud SaaS.** Local means ₹0 cost, privacy (student data never leaves) and no ops
  work. The cost is no access from anywhere and one machine's capacity. LAN mode covers
  colleagues. A college server is a documented upgrade.
* **SQLite vs PostgreSQL.** SQLite needs zero install and is one file for backup. Its limit is a
  single writer, which the job queue handles because writes are short. SQLAlchemy Core keeps
  PostgreSQL a config change.
* **DB queue vs Redis/Celery.** Nothing extra to install, and the queue persists for crash
  recovery. Lower throughput is fine for hundreds of certificates.
* **Tesseract vs cloud OCR/AI.** Free and offline, and student data stays local. Accuracy is lower,
  so OCR-derived evidence can only warn, never accuse. That is a deliberate coupling between
  confidence and verdict severity.
* **Rules-based engine vs ML model.** Rules are explainable to teachers and students. No training
  data existed (no real samples). An ML classifier would be a black box that can't justify a
  "Fake" accusation.
* **Three verdicts, not two.** "Needs review" absorbs uncertainty, which trades automation for
  fairness. The priority order puts avoiding false accusations above automation.
* **Only official hosts are contacted.** This loses nothing (a non-official host is already the
  evidence) and removes SSRF risk.
* **Server-rendered HTML vs SPA.** No build step, works offline, strict CSP, easier for one
  maintainer.
* **Keyboard shortcuts + "next pending".** Optimised for reviewing 100+ items quickly.
* **Not over-engineered.** No microservices, no message broker, no front-end framework.

---

## 25. Cost and how it would scale
**Current cost: ₹0.** Everything is open source or a free public data source (the Udemy S3 store,
public NPTEL/Coursera pages). No AI/LLM APIs, no cloud.

**Upgrade path** (only with a budget; each one is a config change or a small module):

| Need | Upgrade | Approx. cost |
|---|---|---|
| Many concurrent users | PostgreSQL (`DATABASE_URL`) | ₹0 self-hosted; managed ≈ $15–50/month |
| Servers without a persistent disk | Object storage behind the `Storage` interface (S3/R2/MinIO) | ≈ $0.02/GB/month |
| Thousands of certificates/hour | Redis + RQ/Celery behind `JobService.submit`; several workers (already supported with leases) | ₹0 self-hosted; managed ≈ $10–30/month |
| Access from anywhere | College server/VPS + Gunicorn + Caddy/nginx + Let's Encrypt HTTPS | VPS ≈ ₹400–1,500/month |
| Single sign-on | Google Workspace / Microsoft Entra login mapped to `users` | Usually ₹0 if the college has it |

Free hosting tiers (Render, Hugging Face Spaces, PythonAnywhere) were evaluated and rejected for
real data:
* Render's free tier sleeps and wipes its disk
* Hugging Face Spaces has no persistent free storage and is public by default
* PythonAnywhere's free tier restricts outbound internet

---

## 26. Numbers cheat sheet
| Item | Value |
|---|---|
| Python code | about 5,900 lines across 24 modules (+ 21 templates) |
| Tests | 116 passing (115 offline + 1 live); 93 test functions in 12 files |
| Platforms registered | 15 (3 with automatic lookup: Udemy, NPTEL, Coursera) |
| Default port / bind | 8000 / 127.0.0.1 |
| Worker threads | 4 per job (configurable) |
| Job lease | 45 s, heartbeat-renewed; worker polls every 3 s |
| Retention default | 90 days (options: on finalize, 7, 30, 90, keep); checked hourly |
| Upload limits | 100 MB, 500 files per batch; 2,000 sheet rows |
| PDF pages read | 3 |
| OCR width / passes / timeout | 2,000 px / psm 4 + psm 11 / 90 s |
| Image pixel limit | 60 MP |
| Outbound fetch | 15 s timeout, 25 MB max, 5 redirects max |
| NPTEL politeness | 1 request/s, cache 6 h / 300 entries |
| Name thresholds | MATCH token_sort ≥ 92; PARTIAL token_set ≥ 80; name on certificate ≥ 85; course ≥ 80 (edited if < 60) |
| Visual diff | 1,200 px, blur 5×5, threshold 60, identical < 0.2%, not comparable > 25%, contour ≥ 150 px² |
| Duplicate hash | dHash 16×16 (64 hex), candidate at Hamming ≤ 12, then pixel confirmation |
| Login lockout | 5 failures → 15 min; IP limit 20 per 15 min |
| Session lifetime | 12 h |
| Override note | at least 10 characters |
| Logo | ≤ 2 MB, re-encoded PNG |
| Schema version | 3 (migrates from 2) |
| Crash-recovery test | kill -9 at 2/12, resumed to 12/12 in about 51 s |

---

## 27. Likely interview questions with answer points

**Project and problem**
1. *What does your project do, and who is it for?* → Section 1 pitch; teachers; Forms; three
   verdicts.
2. *Why not just check the certificate ID?* → IDs can be real but belong to someone else; names can
   be edited on a real certificate; fake sites show fake "valid" pages. So the app checks ID +
   owner + content + visuals.
3. *What's the hardest part?* → Avoiding false accusations with noisy OCR and unofficial
   platforms. Solved with evidence levels, unvalidated-platform downgrades, and Needs review.

**Architecture and data flow**

4. *Walk me through a teacher uploading a Google Forms ZIP and sheet.* → Section 7.3–7.5, step by
   step.
5. *Why a database queue and not Celery?* → Zero install, persistence, leases for recovery; Redis
   is an upgrade path.
6. *What happens if the laptop shuts down mid-batch?* → The lease expires; on restart the worker
   reclaims the job and only pending items are processed; tested with kill -9.
7. *How does the UI show progress?* → JS polls `/api/jobs/<id>` JSON; counts and display status.
8. *Why SQLAlchemy Core rather than the ORM?* → Explicit SQL, light, portable to PostgreSQL.

**Verification logic**

9. *How do you decide Genuine vs Fake?* → Findings PASS/INFO/WARN/FAIL; `decide()` rules;
   "confirmed" definition; soft warnings downgraded when the issuer confirms.
10. *How do you verify a Udemy certificate with no link, only an image?* → OCR of the ID with
    correction and variants, an existence check at the S3 store, then OCR of the official image
    and a compare.
11. *How do you detect an edited name?* → Official name vs the text on the upload
    (`best_line_similarity`, `compare_names`); visual diff regions; FAIL only on a clear mismatch.
12. *NPTEL is down. What happens?* → UNAVAILABLE → Needs review with manual instructions; never
    Fake.
13. *Why can't Coursera produce Fake?* → Not validated against live pages; scraping a page without
    an API is fragile; the downgrade policy.
14. *How does fake-site detection work?* → Section 10 order; punycode; brand in host; path; IP;
    shorteners.
15. *How do you handle "R. Deekshitha" vs "Deekshitha Ramesh"?* → Token coverage with initials;
    honorifics; thresholds.
16. *What if OCR misreads an ID?* → Variants plus existence checks; an OCR-only ID can't produce a
    FAIL (NOT_FOUND_OCR is a warning).

**Duplicates**

17. *How do you find the same certificate submitted as PDF by one student and JPG by another?* →
    dHash candidate plus pixel confirmation; cross-batch registry.
18. *Why not mark shared certificates Fake?* → It might be a legitimate double upload or a missing
    name; only the issuer naming a different student is proof.

**Security**

19. *How do you stop SSRF?* → An allowlist of outbound hosts; each redirect hop re-checked;
    student-supplied domains are never fetched.
20. *How are passwords and sessions handled?* → scrypt; lockout; IP throttle; session_version;
    cookie flags; CSRF; CSP.
21. *How do you protect against malicious uploads?* → Extension allowlist, size limits, zip-bomb
    limits, Pillow pixel limit, generated storage keys, logo re-encoded.
22. *How is the backup validated?* → Manifest hashes, integrity_check, schema, active admin, size
    and ratio limits, safety backup.

**Reliability and concurrency**

23. *Tell me about a hard bug.* → The PDFium crash, or the WAL header in backups (Section 21, STAR).
24. *Why a semaphore on Tesseract?* → Each OCR process can use many threads; it caps CPU usage on a
    laptop.

**Testing**

25. *How did you test without real certificates?* → Synthetic generation with reportlab/OpenCV,
    mocked fetchers, a live Udemy test, a Playwright walkthrough.
26. *What is not tested and how would you test it?* → Live NPTEL/Coursera (needs real samples and
    network); Windows (run the scripts on Windows; a CI Windows runner could be added).

**Design judgment**

27. *Why not use an AI model to detect fakes?* → Explainability, no training data, cost and
    privacy, false accusations; rules plus the issuer's record are stronger evidence.
28. *How would you scale to a whole university?* → Section 25; PostgreSQL, object storage,
    multiple workers (already lease-safe), HTTPS server, SSO.
29. *What would you do next?* → Validate NPTEL/Coursera with real samples; Windows CI; more
    platforms (LinkedIn, Credly APIs); a direct Google Forms/Drive integration (free API, but needs
    OAuth); make the repo private.
30. *What did you learn?* → Prioritising fairness over automation; native-library thread safety;
    honest status reporting; designing for non-technical users.

**Be ready for an honesty question:** *"How much of this did you write yourself?"*
* If AI tools such as Claude Code helped build it, say so plainly and explain your part: the
  requirements, the decisions (zero cost, Needs-review policy, priorities), reviewing and testing.
* Then prove understanding by explaining any section above in your own words.

Interviewers respect honest use of AI tools. They do not respect claims that fall apart under
follow-up questions.

---

## 28. Glossary
* **OCR**: Optical Character Recognition; reading text from an image (Tesseract).
* **Text layer**: real, selectable text inside a PDF (as opposed to a picture of text).
* **QR code**: square barcode; here it carries a verification URL.
* **dHash**: difference hash; a compact fingerprint of an image's brightness gradients. Similar
  images have a small Hamming distance.
* **Hamming distance**: the number of differing bits between two hashes.
* **SHA-256**: a cryptographic hash; identical only for byte-identical files.
* **Punycode / IDN homograph**: domain names using look-alike Unicode letters, encoded as `xn--…`.
* **SSRF**: Server-Side Request Forgery; tricking a server into fetching internal or attacker URLs.
* **CSRF**: Cross-Site Request Forgery; prevented by per-form tokens.
* **CSP**: Content Security Policy; a browser rule that limits where scripts and styles come from.
* **scrypt**: a slow, memory-hard password hashing algorithm.
* **WAL**: SQLite's Write-Ahead Log mode; readers don't block the writer.
* **Lease**: a time-limited claim on a job; if the worker dies, the lease expires and the job can
  be reclaimed.
* **WSGI / Waitress**: the Python web server interface / a pure-Python server that runs on Windows.
* **Zip bomb**: a tiny ZIP that expands to huge data, blocked by size and ratio limits.
* **Retention**: how long files are kept before automatic deletion.
* **Validated platform**: a platform whose automatic check was confirmed against the live issuer
  with real certificates. Only validated platforms may produce "Fake" from a "not found".
