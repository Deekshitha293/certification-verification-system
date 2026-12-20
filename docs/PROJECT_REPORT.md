# Certificate Verification System: Simple Project Guide (for interview preparation)

**Project:** a web app that detects fake online-course certificates for
**B.N.M. Institute of Technology (BNMIT), Bengaluru**.
**How to use this file:** copy the whole file into ChatGPT (or any AI chat), then paste one of the
prompts from Section 0 underneath it.

---

## 0. Prompts to paste into ChatGPT (after this file)

### Prompt A: teach me (use this first)
```
The document above describes my project. I built it and I have an interview soon, but I don't
fully understand all of it yet. Be my patient teacher.

Rules:
1. Teach ONE lesson at a time, in very simple English, with a real-life example or analogy and a
   small diagram where it helps. Keep each lesson short (one screen).
2. Follow this order: (1) why the project exists, (2) big picture, (3) journey of one batch,
   (4) how one certificate is checked, (5) how Genuine / Fake / Needs review is decided,
   (6) catching tricks, (7) database, (8) background workers and crash recovery, (9) security,
   (10) tech choices, (11) testing, bugs and limitations.
3. At the end of each lesson, ask me 2 simple questions and WAIT for my answers.
4. Check my answers kindly: say what was right, what was missing, then give the model answer in
   simple words. If I was mostly wrong, explain again in a different, simpler way.
5. Only move to the next lesson when I say "next".
6. If I say "simpler", explain again like I am a first-year student.
7. Use only the facts in the document. If something is not in it, say so; do not invent features.
```

### Prompt B: mock interview (use after the lessons)
```
Now act as a friendly but serious interviewer for a software engineering role, asking about my
project described in the document above.
1. Ask ONE question at a time and wait for my answer.
2. Start easy (explain the project) and slowly get harder (design, security, scaling, bugs,
   "what would you do differently").
3. After each answer: give a score out of 10, say what was good, what was missing, and give a
   model answer in 3-5 simple bullet points. Then ask the next question.
4. Every 5 questions, tell me my weak areas.
5. Use only the facts in the document as the truth.
```

---

# PART 1: UNDERSTAND THE PROJECT

## 1. The project in one minute

**Problem:** students at BNMIT must finish online courses (NPTEL/SWAYAM, Udemy, Coursera) and
submit the certificates through a **Google Form**. Some students submit **fake** certificates.
A teacher with 60 to 200 certificates cannot check every one by hand.

**Solution:** a web app that runs on **one college computer**. The teacher uploads the Google Form
sheet and the certificate files. The app checks every certificate like a detective and labels it:

* ✅ **Genuine**: confirmed by the official issuer (for example, Udemy's own records)
* ❌ **Fake**: there is clear proof it is forged
* ❓ **Needs review**: not sure, so the teacher must look

The teacher reviews the unsure ones, then downloads **one Excel sheet** and **one summary PDF**.

**Cost:** ₹0. No cloud, no paid service, no AI API. Student data never leaves the college.

---

## 2. Who uses it

| Person | What they do |
|---|---|
| **Admin** (for example, the HOD or the project owner) | First-time setup, creates staff accounts, settings, backups. Sees all batches. |
| **Staff** (teachers, class advisors) | Upload batches, review results, download reports. See **only their own** batches. |
| **Students** | Do **not** use the app. They only fill the Google Form. |

Nobody can sign up by themselves. Only people the admin creates an account for can log in.

---

## 3. The tricks students use, and what the app does

| Trick | Simple example | How the app catches it | Result |
|---|---|---|---|
| **Fake verification website** | Link to `udemy-certificate-verify.in` instead of `udemy.com` | Compares the website address with the real official addresses | Fake |
| **Made-up certificate ID** | `UC-1234...` that Udemy never issued | Asks Udemy's official store: "does this ID exist?" Answer: no | Fake |
| **Name edited** (e.g. in Canva) | Friend's real certificate with your name typed over it | Reads the name on the upload and compares it with the **official** copy's name | Fake |
| **Someone else's certificate** | Submitting a friend's genuine certificate | Official record says it belongs to a different person than the form says | Fake |
| **Same certificate by two students** | Karan and Meena upload the identical file | Same ID, same file fingerprint, or visually identical picture | Needs review |
| **Not a certificate** | A selfie, a timetable, a blank page | No certificate words, no platform name, no verification link | Needs review ("ask for the real certificate") |
| **Nothing submitted** | Empty row in the form | No file and no link | Needs review |

---

## 4. The three golden rules (the heart of the project)

1. **Never accuse wrongly.** "Fake" only with **hard proof**. Any doubt gives "Needs review".
   *Why:* calling an honest student a cheater is worse than missing one fake.
   * Example: Udemy's website is down, so the app says **Needs review**, not Fake.
2. **The teacher decides.** The app gives evidence; the teacher makes the final call and can
   override any result (an override needs a written reason).
3. **Free and private.** It runs on one college PC. No data goes to any cloud.

---

## 5. The big picture (architecture)

### The restaurant analogy

| Restaurant | This project | Job |
|---|---|---|
| Customer | Teacher's browser | Asks for things |
| Door and guard | Waitress (web server) + login | Lets in only invited staff |
| Waiter | **Flask** (the web app) | Takes the order, shows results |
| Order board | **Job queue** (stored in the database) | List of certificates waiting to be checked |
| Cooks | **4 worker threads** | Do the slow checking in the background |
| Recipe book | **Engine** | The step-by-step checking rules |
| Store room | **Database (PostgreSQL on the server, or the built-in SQLite file) + files folder** | Keeps everything |
| Bill | **Excel + PDF** | Final output |

**Key idea:** the waiter does not cook. Flask saves the work to the queue and answers the teacher
immediately. The workers do the slow part. So the page never freezes.

### Architecture diagram

```
 TEACHER'S BROWSER  (any PC on the college network)
        │  http://<college-pc-ip>:8000
        ▼
 ┌──────────────────────────────────────────────────────────┐
 │ WAITRESS (web server)                                    │
 │ FLASK APP                                                │
 │   auth.py  -> login, logout, lockout                     │
 │   web.py   -> dashboard, upload, results, review, downloads
 │   admin.py -> staff accounts, settings, backup           │
 └───────────┬──────────────────────────────┬───────────────┘
             │ save batch                   │ read results
             ▼                              ▲
 ┌──────────────────────┐        ┌──────────────────────────┐
 │ DATABASE (PostgreSQL │        │ FILE STORAGE (data/files)│
 │ or SQLite) users,    │        │ uploaded certificates    │
 │ batches, queue, logs │        └──────────────────────────┘
 └──────────┬───────────┘
            │ "any work to do?"
            ▼
 ┌──────────────────────────────────────────────────────────┐
 │ BACKGROUND WORKERS (jobs.py): 4 threads                  │
 └───────────┬──────────────────────────────────────────────┘
             ▼
 ┌──────────────────────────────────────────────────────────┐
 │ ENGINE (engine.py): the detective                        │
 │   extract.py  -> read PDF text, OCR images, QR codes     │
 │   links.py    -> real website or fake lookalike?         │
 │   names.py    -> does the name match?                    │
 │   platforms/  -> udemy.py, nptel.py, coursera.py         │
 │   decide()    -> Genuine / Fake / Needs review           │
 └───────────┬──────────────────────────────────────────────┘
             │ only through net.py (safety gate)
             ▼
    OFFICIAL WEBSITES ONLY: Udemy, NPTEL, Coursera

 Results -> database -> reports.py -> Excel sheet + Summary PDF
```

### The project files in 5 groups

```
 1. Web layer       2. Batch + jobs     3. Engine (detective)     4. Storage       5. Output
 web.py             batch.py            engine.py, extract.py     db.py            reports.py
 auth.py            jobs.py             links.py, names.py        storage.py       (Excel + PDF)
 admin.py                               net.py, platforms/        backup.py
```

Other important files:
* `run.py`: starts and stops the app. `start.bat`, `start_lan.bat`, `stop.bat`, `setup_windows.bat`
  are one-click Windows scripts.
* `templates/`: the HTML pages. `static/`: the BNMIT orange-and-navy design, logo and fonts.
* `tests/`: 123 automated tests.

---

## 6. The journey of one batch (end-to-end data flow)

```
 STEP 1  Students fill the Google Form (name, USN, email, link, certificate file)
            │
 STEP 2  Teacher downloads: responses sheet (.csv/.xlsx) + ZIP of uploaded files
            │
 STEP 3  Teacher logs in -> "New batch" -> uploads sheet + ZIP -> "Start checking"
            │
 STEP 4  batch.py reads the sheet (finds the Name / USN / Email / Link columns by itself),
         opens the ZIP, and matches each file to its student (by USN or name in the file name)
            │
 STEP 5  One row per student is saved in the database (state = pending).
         Files are saved in data/files. The teacher sees a progress bar right away.
            │
 STEP 6  The background workers pick up pending rows, 4 at a time, and run the ENGINE
            │
 STEP 7  Each result (verdict + evidence) is saved. The page updates live.
            │
 STEP 8  When all are done: duplicate check across the whole batch (and older batches)
            │
 STEP 9  Teacher opens each "Needs review" result, sees the evidence side by side,
         clicks Genuine or Fake (with a reason if overriding)
            │
 STEP 10 Teacher clicks "Finalize" -> decisions are locked
            │
 STEP 11 Teacher downloads the Excel sheet + Summary PDF (marked FINAL)
```

Batch states shown to the teacher: **Draft → Processing → Needs Review → Completed**.

---

## 7. How one certificate is checked (the detective steps)

```
 1. READ      Get text from the PDF. If it is a photo or scan, use OCR (Tesseract).
              Also read QR codes and links inside the file.
 2. IS IT A CERTIFICATE?   No certificate words, no platform, no link -> "Not a certificate"
 3. CHECK LINKS   Each link: official site, fake lookalike, short link, or unknown?
 4. FIND PLATFORM + ID   e.g. Udemy + UC-xxxx, or NPTEL + roll number
 5. ASK THE REAL ISSUER   "Does this certificate exist? Who is it issued to?"
 6. COMPARE   Name on upload vs official name; course; picture-to-picture comparison;
              form name vs official owner
 7. DECIDE    Genuine / Fake / Needs review, with every reason written in plain English
```

**OCR** = Optical Character Recognition: reading text from an image, like Google Lens.
The app uses **Tesseract**, a free OCR program that runs offline.

**Every check produces a "finding"** with a level:

| Level | Meaning | Example |
|---|---|---|
| PASS | Good evidence | "Udemy confirms this certificate is issued to Priya Sharma" |
| INFO | Just a note | "Same file uploaded twice by the same student" |
| WARN | Something unclear | "Udemy could not be reached right now" |
| FAIL | Hard proof of fake | "This certificate ID does not exist at Udemy" |

---

## 8. How the final verdict is decided

```
            Any FAIL finding?
              │
        yes ──┴── no
         │         │
       FAKE     Confirmed by the official issuer
                AND (name found on the certificate OR identical official file)
                AND no warnings?
                   │
             yes ──┴── no
              │         │
          GENUINE   NEEDS REVIEW
```

Important safety rules:
* **Website down or slow → Needs review**, never Fake.
* **Text read by OCR** (which can make mistakes) can only **warn**, never accuse.
* **Name only from the file name** (not from the form) → never Fake.
* **Platforms not fully tested (NPTEL, Coursera)** can never produce Fake on their own.
* A teacher's decision **always replaces** the automatic result in the reports.

---

## 9. The platforms

| Platform | How it is checked | Can it say Fake by itself? | Tested how |
|---|---|---|---|
| **Udemy** | Udemy keeps every real certificate on its official storage (`udemy-certificate.s3.amazonaws.com`). The app checks whether the ID exists, then reads the official copy and compares name, course and picture. | **Yes** | Tested **live** against the real Udemy store |
| **NPTEL / SWAYAM** | Reads the roll number (e.g. `NPTEL23CS01S1234567`) and course code. Opens **only the certificate's own official link** (from its QR code) on nptel.ac.in and compares. Slow and polite: 1 request per second, results cached 6 hours. | **Only** if the roll number was read exactly from the PDF text (not OCR). Otherwise Needs review. | Mocked tests only (NPTEL's site was blocked from the development machine) |
| **Coursera** | No official API. Reads the public `coursera.org/verify/<ID>` page. | **No.** Always Needs review when unsure, with a clear message. | Mocked tests only |
| **15 others** (LinkedIn Learning, Credly, Microsoft Learn, edX…) | Fake-website detection, plus a one-click official link for the teacher to check by hand | No | Unit tests |

**Udemy OCR trick:** OCR often confuses `1/l/I`, `0/O`, `5/s`. The app fixes common mistakes and
tries the most likely versions of the ID against Udemy until one exists.

---

## 10. Catching the tricks (simple explanations)

### Fake websites (`links.py`)
Checks, in order:
1. A raw IP address instead of a name → fake
2. Punycode (letters from other alphabets that look English, e.g. Cyrillic "о") → fake
3. The real official domain (e.g. `udemy.com`, `nptel.ac.in`) → official
4. A short link (bit.ly) → follow it safely and check where it ends
5. A brand name inside a different domain (`udemy-certificate-verify.in`, `c0ursera.net`,
   `udemmy.com`) → fake lookalike
6. Anything else → unknown (warning)

The app **never opens** a fake website. Being on a fake domain is already the proof.

### Names (`names.py`)
Indian names are written many ways: "R. Deekshitha", "Deekshitha R", "DEEKSHITHA RAMESH".
The app removes titles (Mr, Dr, Smt…), ignores order and capitals, accepts initials, and allows
small OCR errors. Result: MATCH, PARTIAL or MISMATCH. Only a **clear** mismatch counts.

### Duplicates
Two submissions are "the same" if they have:
1. the same certificate ID, or
2. the exact same file (same **SHA-256** fingerprint), or
3. a visually identical picture (a picture fingerprint called **dHash**, then a pixel comparison
   to confirm).

| Category | When | Result |
|---|---|---|
| Duplicate submission | Same student uploaded twice | Just a note |
| Possible shared certificate | Different students | Needs review |

It also remembers certificates from **older batches** (the `registry` table), so reusing a
senior's certificate next year is caught. A duplicate alone never makes something Fake.

### Edited certificates
* Picture comparison with the official copy shows **where** it changed ("student name area").
* PDF metadata that mentions editing tools (Canva, Photoshop, Word, iLovePDF) → warning.
* Genuine Udemy PDFs are pure images; a typed text layer is suspicious → warning.

### Not a certificate
If there are no certificate words ("certificate", "completion"…), no platform name and no link,
the app says **"This is not a certificate, ask the student for the real one"**, instead of a
confusing Fake.

---

## 11. Teacher workflow and downloads

* **Dashboard:** counts, pending reviews, recent batches.
* **Review screen:** the student's upload and the official copy **side by side**, evidence cards,
  differing words highlighted, buttons Confirm Genuine (G) / Confirm Fake (F) / Keep Needs review (R),
  "next pending" to move fast.
* **Check again** re-runs the automatic check but **keeps** the teacher's decision.
* **Finalize** locks all decisions. **Reopen** unlocks them.
* **Downloads (only two):**
  * **Excel sheet:** tab "Students" (USN, name, email, platform, course, certificate ID,
    colour-coded Status, reason, decided by, link), sorted by USN; tab "Summary" with totals.
  * **Summary PDF:** BNMIT header, totals, one line per student, a "Verified by / Signature / Date"
    line for the HOD.
  * Both say **PROVISIONAL** before finalizing and **FINAL** after.
  * Each student page also has a **per-student PDF** with every check, for disputes.
  * Earlier versions had CSV, a wide PDF and a ZIP package. They were **removed after feedback**
    that there were too many files.

---

## 12. The database

The app works with **two databases**, using the same code:

* **PostgreSQL** (the department server). A free database server that runs on the same PC. Many
  teachers and workers can write at the same time. It is used when `DATABASE_URL` is set in `.env`.
* **SQLite** (one laptop). The whole database is **one file** (`data/certverify.db`), with no
  database server. It is used when `DATABASE_URL` is not set.

Both cost ₹0, and both keep all data on the college PC.

```
 data/
 ├── certverify.db     <- all text data (the database)
 ├── files/            <- uploaded certificate files; the database stores only their address
 ├── secret_key        <- signs login sessions
 └── logs/app.log      <- what the app did
```
The `data/` folder is in `.gitignore`, so student data is **never pushed to GitHub**.

| Table | Think of it as | What's inside |
|---|---|---|
| **users** | Staff register | email, name, **password hash** (not the password), role, active, failed logins, locked until |
| **jobs** | One row per **batch** | title, class/section, created by, status, finalized by and when |
| **items** | One row per **student's certificate** | name, USN, email, link, file address, automatic result (JSON with all evidence), teacher decision + note, reviewed by, fingerprints |
| **registry** | Memory of every certificate seen | platform, certificate ID, student, fingerprints, used to catch reuse across batches |
| **audit_log** | CCTV recording | who did what, when, from which IP (login, upload, override, download, delete) |
| **settings** | Notice board | institution name, address, department, logo, file-retention rule |
| **meta** | Version sticker | database version, so upgrades migrate automatically |

```
 users ──creates──> jobs (batch) ──has many──> items (one per student)
   │                                             │
   │<──────────── reviewed_by ───────────────────┘
   └──> audit_log                                └──> registry (catches reuse)
```

Smart details:
* **SQLAlchemy Core:** the code is not tied to one database. The same queries run on PostgreSQL and
  SQLite, and the tests run on both.
* **No double work (PostgreSQL):** a worker takes a batch with `SELECT … FOR UPDATE SKIP LOCKED`.
  That means "lock the row I take, and skip rows another worker has already locked". Two workers
  can never take the same batch.
* **No lost updates:** reviews, re-checks, uploads to a draft and finalizing first lock the batch
  row. Two teachers clicking at the same moment cannot overwrite each other, and a review cannot
  sneak in while a batch is being finalized.
* **WAL mode (SQLite):** the web pages and the workers can read and write at the same time.
* **Moving to PostgreSQL:** `migrate_to_postgres.bat` first backs up the old file. It then copies
  every table in one transaction and checks the row counts, a SHA-256 checksum of every table and
  every relationship. If anything differs, nothing is kept. The old file is never changed, so going
  back is one line in `.env`.
* **Retention:** uploaded files are deleted automatically (after finalizing, or after 7/30/90 days;
  default 90). Results and decisions are kept.
* **Backup and restore:** one ZIP with every table as a JSON file, a manifest and a SHA-256
  checksum of every file and table. It works the same on both databases, and a backup from one
  restores into the other. Restore checks everything first (checksums, row counts, types,
  relationships, at least one admin) and makes a safety backup. It then replaces the data in one
  transaction, so a failure changes nothing.

---

## 13. Background workers and crash recovery

* The **queue lives in the database**. Each batch being worked on has a **45-second lease**
  (like a library book loan), renewed every few seconds while the worker is alive.
* If the PC crashes or restarts, the lease runs out, and on restart the worker **continues** with
  the certificates still marked `pending`. Finished ones are never redone.
* Tested by killing the process at 2 of 12 certificates: it restarted and finished 12 of 12.
* **4 worker threads** check 4 certificates at the same time.
* Two thread-safety problems were solved: the PDF library (PDFium) crashes if two threads use it at
  once, so a lock lets only one in at a time; Tesseract OCR is limited to the number of CPU cores.

---

## 14. Security

### Layers of protection

```
 Layer 1  NETWORK      Only reachable inside the college network, not from the internet
 Layer 2  LOGIN        Invite-only accounts, strong password hashing, lockout
 Layer 3  PERMISSIONS  Staff see only their own batches; admin pages are admin-only
 Layer 4  WEB ATTACKS  CSRF tokens, strict Content Security Policy, no framing, safe cookies
 Layer 5  UPLOADS      Size limits, file-type checks, safe file names, no path tricks
 Layer 6  OUTGOING     The app talks ONLY to official websites (net.py allowlist)
 Layer 7  AUDIT        Every important action is recorded
```

| Protection | In simple words | Stops |
|---|---|---|
| **scrypt password hashing** | Passwords are turned into a one-way scrambled code; even the database doesn't know them | Leaked database revealing passwords |
| **Lockout** | 5 wrong passwords → locked 15 minutes; 20 failures per IP per 15 minutes | Password guessing |
| **No self sign-up** | Only the admin creates accounts; the first admin needs a one-time setup code | Strangers getting in |
| **Session cookie** | Signed, HttpOnly (JavaScript can't read it), expires in 12 hours; changing a password logs out all devices | Stolen sessions |
| **Ownership check** | Another teacher's batch shows "404 not found" (doesn't even admit it exists) | Teachers seeing others' data |
| **CSRF token** | A secret code on every form | A bad website clicking buttons on your behalf |
| **CSP + X-Frame-Options** | The browser runs only our scripts and won't show the app inside other sites | Script injection, click-jacking |
| **Excel formula protection** | A name starting with `=` gets a `'` in front | A student hiding a formula in their name |
| **net.py allowlist (SSRF protection)** | The server only contacts official sites, re-checked on every redirect | A student's link making our server visit internal college systems |
| **Audit log + override note** | Every override needs a reason of at least 10 characters and is logged | Silent changes, disputes |

### Honest weak spots (say these in the interview; it shows maturity)

| Weak spot | Why it matters | Free fix |
|---|---|---|
| No HTTPS on the college network | Passwords travel unencrypted on the LAN | HTTPS with Caddy and an internal certificate, or Tailscale |
| Database file not encrypted | Anyone with access to the PC can copy `data/` | BitLocker, strong Windows password, locked room |
| One PC | Disk failure loses data | Weekly backup to another drive |

**Is it ready for an institution?** Yes for a department pilot on a trusted college network. For
the whole university at once: a proper server and HTTPS (PostgreSQL is already supported).

---

## 15. Technology choices and why

| Technology | What it does | Why this one |
|---|---|---|
| **Python 3.12** | Main language | Great libraries for PDFs, images, OCR |
| **Flask** | Web framework | Simple, small, easy to understand |
| **Waitress** | Production web server | Works on Windows (Gunicorn doesn't) |
| **PostgreSQL 16 / SQLite + SQLAlchemy Core** | Database | PostgreSQL: many users at once, ₹0 self-hosted. SQLite: one file, no install. One codebase for both |
| **psycopg 3** | PostgreSQL driver | Official modern driver, ready-made Windows wheels (no compiler) |
| **Tesseract** | OCR | Free, offline, student data stays local |
| **pypdf + pypdfium2** | Read PDF text and render PDF pages to images | Free and reliable |
| **OpenCV + Pillow** | Image processing, QR codes, picture comparison | Industry standard, free |
| **RapidFuzz** | Fuzzy name matching | Fast, handles typos and OCR errors |
| **openpyxl / reportlab** | Create the Excel sheet / PDF | Pure Python, free |
| **Flask-WTF** | CSRF protection | Standard for Flask |
| **Plain HTML + CSS + a little JavaScript** | Pages | No build step, fast, works offline, strict security policy possible |
| **pytest + ruff + GitHub Actions** | Tests, code style, automatic testing on every push | Standard Python tools, free |

**Why rules, not AI/ML?**
* No real training data was available.
* A teacher must be able to **explain** why a student is called Fake; an ML model is a black box.
* AI APIs cost money and would send student data outside.

---

# PART 2: INTERVIEW PREPARATION

## 16. Ready answers

**20-second pitch**
> "Students submit online-course certificates through Google Forms, and some are fake: edited
> names, fake verification websites, or someone else's certificate. I built a web app for BNMIT
> that reads each certificate, checks it against the issuer's official record, and labels it
> Genuine, Fake or Needs review, with evidence. It only says Fake with clear proof, the teacher
> makes the final decision, and it runs free on a college PC, so student data stays private."

**1-minute technical pitch**
> "It's a Flask app served by Waitress on a college PC. A teacher uploads the Google Form sheet
> and a ZIP of certificates. The app matches files to students and saves one job per certificate
> in SQLite. Four background worker threads pick up the jobs and run a rules-based engine: it
> extracts text with pypdf or Tesseract OCR, reads QR codes, classifies links to catch lookalike
> websites, looks the certificate up at the official issuer through an allowlisted network layer,
> compares names, course and the picture with the official copy, and decides Genuine, Fake or
> Needs review. Fake needs a hard-evidence finding; anything uncertain goes to the teacher. After
> review and finalizing, the teacher downloads one Excel sheet and one summary PDF. It has
> invite-only accounts, CSRF and CSP protection, crash recovery via a database-backed job queue,
> backups, and 123 automated tests."

---

## 17. Testing

* **123 tests pass** (122 offline + 1 live Udemy check). Code-style check (`ruff`) is clean.
  **GitHub Actions** runs the tests automatically on every push.
* All test certificates are **synthetic** (generated by code). No real student data in tests.
* The internet is **mocked** in tests (fake responses), so tests are fast and repeatable.
* A real browser walkthrough with **Playwright**: setup, upload, review, finalize, downloads,
  wrong-password login.
* Crash recovery tested by killing the process mid-batch.
* The app has been run on Windows on my own laptop.
* **Not tested live:** NPTEL and Coursera (their sites were blocked from the development machine),
  so they never produce Fake automatically.

---

## 18. Real bugs I fixed (STAR stories)

STAR = **S**ituation, **T**ask, **A**ction, **R**esult.

1. **App crashed when checking many PDFs at once.**
   S: the batch hung. T: find the cause. A: logs showed a memory error inside the PDF library;
   it isn't safe with multiple threads, so I added a lock so only one thread uses it at a time.
   R: stable in repeated parallel runs. Lesson: native libraries need care with threads.
2. **Restored backups wouldn't open.**
   The backup copy still carried a "WAL mode" flag in the database header, so it expected an extra
   file that didn't exist. I reset those header bytes. Found by testing the real flow in a browser,
   then I added an automated test.
3. **Duplicate detection gave false alarms.**
   Two different students' certificates from the same template looked "almost identical" by the
   picture fingerprint. Fix: the fingerprint only suggests a candidate; a pixel comparison confirms.
4. **Dashboard showed 6 duplicates when there were 0.**
   The database search for "DUPLICATE" also matched an empty `"duplicates": []` list, because
   SQLite's LIKE ignores capital letters. Fixed with an exact pattern and a regression test.
5. **The same student appeared twice** when a teacher uploaded both the sheet and the ZIP.
   Added matching of files to sheet rows by USN or name.
6. **Selfies and timetables were confusing results.** Added "Not a certificate" detection that asks
   for the real certificate instead of a misleading verdict.
7. **Coursera parser broke on names with apostrophes** ("O'Brien"). Fixed the pattern.
8. **A test that tested nothing:** a tamper test flipped a byte that was already zero. Lesson: make
   sure a test fails without the fix.

---

## 19. Limitations (be honest)

| Area | Status |
|---|---|
| Udemy | Working and tested live |
| NPTEL | Built safely; tested with mocked data only; needs real samples to validate |
| Coursera | No public API; never says Fake by itself |
| Blurry phone photos | OCR may misread, so they go to Needs review (by design) |
| Scale | One PC; good for a department |
| Security | No HTTPS on LAN and no disk encryption by default (fixes in Section 14) |
| Drive/OneDrive links | Work only if shared publicly |
| GitHub repo | Was public, with real certificate IDs in old history; should be private |

---

## 20. Trade-offs (why I chose X over Y)

| Choice | Alternative | Why |
|---|---|---|
| Local app | Cloud app | ₹0, private data, no server to manage; cost: only reachable on campus |
| PostgreSQL + SQLite fallback | PostgreSQL only | PostgreSQL for the shared server; SQLite stays for a single laptop and as the rollback path |
| Database queue | Redis / Celery | Nothing extra to install, survives crashes; fast enough for hundreds of certificates |
| Tesseract | Cloud OCR / AI | Free, offline, private; less accurate, so OCR alone can only warn |
| Rules engine | Machine learning | Explainable, no training data needed |
| Three verdicts | Two (real/fake) | "Needs review" protects honest students |
| Server-rendered pages | React app | Simpler, no build step, stricter security |

---

## 21. Cost and scaling

**Today: ₹0.** Open-source tools and free public official sources only.

| If we need… | Upgrade | Rough cost |
|---|---|---|
| Many users at once | PostgreSQL (done) | ₹0 self-hosted |
| Access from anywhere | College server or VPS + HTTPS | VPS ≈ ₹400–1,500/month |
| Thousands of certificates per hour | Redis + more workers | ₹0 self-hosted |
| College Google/Microsoft login | Single sign-on | Usually ₹0 |

Free hosting (Render, Hugging Face, PythonAnywhere) was rejected: they sleep, wipe the disk, are
public by default, or block outbound internet.

---

## 22. Numbers to remember

| Item | Value |
|---|---|
| Tests | 123 (122 offline + 1 live) |
| Worker threads | 4 |
| Job lease | 45 seconds |
| Login lockout | 5 wrong tries → 15 minutes; 20 per IP per 15 minutes |
| Session length | 12 hours |
| Override reason | at least 10 characters |
| Upload limit | 100 MB per upload |
| PDF pages read | first 3 |
| NPTEL politeness | 1 request/second, 6-hour cache |
| File retention default | 90 days |
| Platforms known | 15 (automatic lookup for Udemy, NPTEL, Coursera) |
| Default address | `http://127.0.0.1:8000` (LAN mode shares it on the college network) |

---

## 23. Common interview questions with simple answers

1. **What does your project do?** Use the 20-second pitch (Section 16).
2. **Why did you build it?** Teachers spend hours checking certificates by hand and still miss
   fakes; fake certificates are easy to make with Canva or fake websites.
3. **Why three results instead of Real/Fake?** To protect honest students. If not sure, a human
   decides.
4. **What happens if Udemy is down?** Needs review with the official link to check later. Never Fake.
5. **How do you detect a fake website?** Compare the domain with official domains; catch brand
   names inside other domains, lookalike letters (0 for o), punycode and raw IPs.
6. **How do you know a name was edited?** Compare the name on the upload with the name on the
   official copy from the issuer, plus a picture comparison that shows the changed area.
7. **What is OCR and its problem?** Reading text from images; it makes mistakes, so OCR-only
   evidence can warn but never accuse.
8. **Why background workers?** One check can take 5–30 seconds; the page must not freeze.
9. **What if the PC restarts mid-batch?** The queue is in the database with a lease; work resumes
   where it stopped.
10. **Why PostgreSQL, and why keep SQLite?** PostgreSQL lets many teachers and workers write at
    once, and its row locks (`FOR UPDATE SKIP LOCKED`) stop duplicate job processing. SQLite stays
    for a single laptop and as the rollback: the migration never changes the old file.
10a. **How did you migrate safely?** First a verified backup. Then a copy inside one transaction,
    checking row counts, a SHA-256 of every table, relationships and id counters. On any
    difference, everything is rolled back. Tests cover a failure half-way, a re-run and the way
    back.
11. **How are passwords stored?** As scrypt hashes, never plain text, plus lockout.
12. **What is CSRF?** A trick where another website makes your logged-in browser submit a form.
    Every form has a secret token to stop it.
13. **What is SSRF and how do you stop it?** Tricking a server into visiting internal addresses
    through a user's link. The app only contacts an allowlist of official sites, checked on every
    redirect.
14. **How do you find duplicates?** Same ID, same SHA-256 file hash, or same picture (dHash +
    pixel check), across batches too.
15. **How do you match Indian names?** Normalize, ignore order and titles, accept initials, fuzzy
    match for OCR errors.
16. **How did you test without real certificates?** Generated synthetic certificates in code,
    mocked the internet, plus one live Udemy test and a browser walkthrough.
17. **Hardest bug?** The PDF library crash under threads (Section 18, story 1).
18. **What would you improve?** HTTPS on the LAN, validating NPTEL with real certificates, college
    single sign-on, testing the Windows scripts on a real Windows PC.
19. **Is student data safe?** It never leaves the college PC; invite-only access; audit log; known
    gaps are HTTPS and disk encryption, both free to fix.
20. **Why not use AI?** Needs paid APIs or training data, sends data outside, and can't explain a
    Fake accusation.
21. **What did you learn?** Designing for fairness (no false accusations), thread safety, honest
    testing (mocked is not the same as live), and listening to users (simplified downloads).
22. **Did you use AI tools to build it?** Answer honestly. A good answer: "Yes, I used AI coding
    assistants to speed up writing code, but I made the design decisions, tested it end to end,
    ran it on my machine and I can explain every part." Then prove it by explaining clearly.

---

## 24. Glossary (simple words)

| Word | Simple meaning |
|---|---|
| **Flask** | Python tool to build websites |
| **Waitress** | Program that serves the Flask app to browsers |
| **SQLite** | A database stored as one file |
| **SQLAlchemy** | Python library to talk to databases without tying the code to one database |
| **OCR / Tesseract** | Reading text from images / the free program that does it |
| **QR code** | Square barcode that usually holds a link |
| **Hash (SHA-256)** | A unique fingerprint of a file; same file = same hash |
| **dHash** | A fingerprint of how a picture looks; similar pictures = similar dHash |
| **Fuzzy matching** | Comparing text while allowing small differences or typos |
| **Job queue** | A to-do list of work for background workers |
| **Worker thread** | A helper that does work in the background |
| **Lease** | A timed claim on a job; if the worker dies, the claim expires and work resumes |
| **WAL mode** | SQLite setting that lets reading and writing happen together |
| **PostgreSQL** | A free database server; many users can write at the same time |
| **Transaction** | A group of changes that is saved all together or not at all |
| **Row lock / SKIP LOCKED** | "This row is mine for now"; others skip it instead of waiting |
| **Migration** | Copying the data from the old database to the new one, then checking it |
| **CSRF** | Attack that tricks your browser into submitting a form |
| **CSP** | Browser rule: only run scripts from our own app |
| **SSRF** | Attack that tricks a server into visiting places it shouldn't |
| **Allowlist** | A list of the only things that are permitted |
| **scrypt** | A slow, safe way to scramble passwords |
| **Audit log** | Record of who did what and when |
| **Finalize** | Lock the teacher's decisions for a batch |
| **Mocked test** | A test where the internet is replaced by fake responses |
| **CI (GitHub Actions)** | Tests run automatically on GitHub after every push |
| **LAN** | The college's internal network |
| **Punycode** | How non-English letters are written in web addresses (used by fake lookalike sites) |
