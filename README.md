# Certificate Verification System

Finds **fake online-course certificates** (Udemy, Coursera, …) that students submit to their
institution. Built for teachers and evaluators who collect certificates in bulk through Google Forms
or Microsoft Forms.

**It runs entirely on one laptop or college computer, at ₹0 / $0 recurring cost.** No cloud account,
paid API, hosted database or AI key is needed. See [Cost & Infrastructure](#cost--infrastructure).

---

## What it catches

| Trick students use | How it is detected | Result |
|---|---|---|
| Fake "verification" website (`udemy-certificate-verify.in`, `c0ursera.net`, raw IP, look-alike Unicode) | The link's domain is compared with the issuer's real domains; short links (bit.ly…) are followed | **Fake** |
| Invented certificate ID | ID looked up at the issuer's public record (Udemy's official certificate store, Coursera's verify page) | **Fake** |
| Real certificate with the **name or course edited** (Photoshop, Canva, PDF editors) | OCR + comparison with the issuer's official copy, plus a pixel comparison that pinpoints the changed area. Shown side by side to the teacher | **Fake** |
| Someone else's genuine certificate | Name on the issuer's record vs the student's name (tolerant of initials and order: "R. Deekshitha" = "Deekshitha Ramesh") | **Fake** |
| Certificate re-typed in an editor | Genuine Udemy PDFs are image-only; typed text and editor metadata (Canva, Word, iLovePDF…) are flagged | **Fake** / Needs review |
| Same certificate submitted by two students | Duplicate IDs in the batch and in earlier batches | Needs review |

**"Fake" only on hard evidence.** Anything uncertain (platform unreachable, unsupported platform,
unreadable scan, name only partly matching) becomes **Needs review** with the reason and the official
link. A teacher then confirms it as Genuine or Fake with a note. The teacher's decision is what the
reports show, and every decision is recorded in the activity log.

### Platforms
* **Automatic confirmation (free public records, no API key):** Udemy (tested with real
  certificates), Coursera (implemented; see [limitations](#known-limitations)).
* **Fake-site detection + one-click manual check:** LinkedIn Learning, Credly (IBM / AWS / Cisco
  badges), Microsoft Learn, NPTEL / SWAYAM, edX, HackerRank, Simplilearn, Great Learning, Infosys
  Springboard, Google, AWS Skill Builder, freeCodeCamp. Add more in `certverify/links.py`.

---

## Quick start (laptop or college PC)

You need **Python 3.12 or newer** and **Tesseract OCR**. Both are free.

### 1. Install Tesseract OCR (free, open source)
* **Windows:** install the free build from the University of Mannheim
  (<https://github.com/UB-Mannheim/tesseract/wiki>) and keep the default folder
  `C:\Program Files\Tesseract-OCR`. The app finds it there automatically.
* **macOS:** `brew install tesseract`
* **Ubuntu/Debian:** `sudo apt install tesseract-ocr`

### 2. Get the code and install
```bash
git clone https://github.com/deekshitha293/certification-verification-system.git
cd certification-verification-system
python -m venv .venv
```
Activate the virtual environment:
* Windows: `.venv\Scripts\activate`
* macOS/Linux: `source .venv/bin/activate`

```bash
pip install -r requirements.txt
```

### 3. Run it
```bash
python run.py
```
Open <http://localhost:8000>. **The first time**, the console prints a one-time setup link
(`http://localhost:8000/setup?token=…`). Open it to create the administrator account. Then add
colleagues under **Staff accounts**.

(Alternative: `python run.py create-admin` creates the administrator in the console.)

### Or: Docker (also free)
```bash
docker compose up --build
```
Then open <http://localhost:8000>; the setup link is printed in the container log
(`docker compose logs app`). Data is kept in `./data`.
Note: Docker Engine on Linux is free; Docker Desktop on Windows/macOS is free for personal use,
education and small organisations (check Docker's current terms for large institutions). Docker is
optional: `python run.py` does the same without it.

### Letting colleagues use it from other computers (same college network)
```bash
python run.py --lan
```
The console prints addresses such as `http://192.168.1.25:8000`. Colleagues on the same Wi-Fi/LAN
open that address and sign in with their own accounts. The host computer must stay on.
* Windows may ask to allow Python through the firewall: allow it for **private** networks only.
* Traffic on the LAN is plain HTTP. Use this only on a trusted college network, never on public
  Wi-Fi. For HTTPS on a permanent college server, see the upgrade path below.

---

## How teachers use it

1. **Form responses sheet (links).** Google Forms: *Responses → ⋮ → Download responses (.csv)*.
   Microsoft Forms: *Responses → Open results in Excel*. Upload the file. The name, roll number,
   e-mail, course and link columns are detected automatically. A ready-made column template can be
   downloaded from the start page.
2. **Certificate files.** Upload many PDFs or images, or a ZIP. Google Forms keeps uploaded files in
   a Drive folder, which downloads as a ZIP. Files named the Google Forms way
   (`file - Student Name.pdf`) are matched to the student.
3. **Single check.** Paste one link and/or upload one file.

**Results:** a live table with a filter and search. Each certificate has a review page: the student's
upload and the official copy side by side, every check performed, **Mark genuine / Mark fake** with a
note, **Check again**, and previous/next navigation.

**Downloads:** **Excel** (colour-coded, filterable, summary sheet), **PDF report**, **CSV**, and a
**PDF per student**. All of them include the automatic result, the teacher's decision and the final status.

**Accounts:** administrators see all batches and manage staff accounts and the activity log. Staff see
their own batches. Passwords are salted and hashed (scrypt). Accounts lock after repeated wrong
passwords, and a password change signs out other sessions.

---

## Privacy & data handling

Everything is stored **on the computer running the app**, in the `data/` folder:

| Path | Contents |
|---|---|
| `data/certverify.db` | SQLite database: accounts, batches, results, teacher decisions, activity log |
| `data/uploads/<batch>/` | Uploaded certificates and the official copies used for comparison |
| `data/logs/app.log` | Technical log (batch ids and counts, no certificate contents) |
| `data/secret_key` | Generated once; signs login sessions |

* `data/`, `.env`, databases, logs, spreadsheets, ZIPs and exported reports are in `.gitignore` and
  are **never committed**.
* Batches and their files are deleted automatically after `RETENTION_DAYS` (default 90), or at once
  with **Delete batch**. `KEEP_UPLOADED_FILES=false` deletes uploads right after checking (the
  side-by-side view is then unavailable).
* The server only contacts official issuers (Udemy's certificate store, coursera.org, Google
  Drive for shared files, URL shorteners). It **never opens a student-supplied unknown website**.
* **Back up** by copying the `data/` folder while the app is stopped.
* Tests use synthetic certificates only.

**Repository visibility:** the GitHub repository is currently **public**. Before the project is used
with real students, make it **private** (free on GitHub: *Settings → General → Danger Zone →
Change visibility*). The code contains no secrets, but a private repository keeps the institution's
configuration and future issues or discussions out of public view.

---

## Cost & Infrastructure

### Current ₹0 setup (everything required is free)

| Component | What we use | Type | Required? | Cost |
|---|---|---|---|---|
| Language / web framework | Python 3.12+, Flask, Flask-WTF | Free / open source | Required | ₹0 |
| Web server | Waitress (all OS); Gunicorn (Linux, optional) | Free / open source | Required (Waitress) | ₹0 |
| Database | SQLite via SQLAlchemy (single local file) | Free / open source | Required | ₹0 |
| File storage | Local folder `data/uploads` | Free (your disk) | Required | ₹0 |
| OCR | Tesseract OCR, run locally | Free / open source | Required | ₹0 |
| Image analysis | OpenCV, Pillow, NumPy | Free / open source | Required | ₹0 |
| PDF reading | pypdf, pypdfium2 | Free / open source | Required | ₹0 |
| QR codes | OpenCV QR detector (local) | Free / open source | Required | ₹0 |
| Reports | openpyxl (Excel), reportlab (PDF), csv | Free / open source | Required | ₹0 |
| Name matching | RapidFuzz | Free / open source | Required | ₹0 |
| Staff accounts | Own database + Werkzeug scrypt hashing + signed sessions | Free / open source | Required | ₹0 |
| Background jobs | Database-backed queue + local worker thread | Free / open source | Required | ₹0 |
| Udemy verification | Udemy's public certificate files (`udemy-certificate.s3.amazonaws.com`), no key | Free public data | Required for Udemy | ₹0 |
| Coursera verification | Public `coursera.org/verify/…` pages, no key | Free public data | Required for Coursera | ₹0 |
| Internet connection | Needed only to look up issuers; without it results become "Needs review" | Existing connection | Required for online checks | ₹0 extra |
| Docker | Optional packaging | Free (Engine); Desktop free for education/small orgs | Optional | ₹0 |
| Code hosting | GitHub free plan (private repos are free) | Free tier | Optional | ₹0 |
| CI tests | GitHub Actions (free minutes for private repos, unlimited for public) | Free tier | Optional | ₹0 |
| AI / LLM APIs | **Not used** | – | – | ₹0 |

### Optional future paid infrastructure (only if the college approves a budget)

None of these is needed today. Each one is a configuration change or a small module, not a rewrite.

| Upgrade | Why you might want it | Free alternative | Approx. cost if paid | How to switch |
|---|---|---|---|---|
| PostgreSQL | Many simultaneous users on a central server | Self-hosted PostgreSQL on the college server (free) | ₹0 self-hosted; managed ≈ $15–50/month | Set `DATABASE_URL=postgresql+psycopg://…`, `pip install psycopg[binary]` |
| Object storage (S3, R2, GCS, MinIO) | Servers without persistent disk | Local disk / MinIO self-hosted (free) | ≈ $0.015–0.023 per GB/month + requests | Add a backend in `certverify/storage.py` (`Storage` interface) |
| Redis + RQ/Celery | Thousands of certificates per hour, several servers | Built-in DB queue (current) | ₹0 self-hosted; managed ≈ $10–30/month | Replace `JobService` worker with a queue consumer |
| College server / VPS | Access from anywhere, always on | A college PC with `python run.py --lan` | VPS ≈ ₹400–1,500/month | `gunicorn -c gunicorn.conf.py wsgi:app` behind nginx/Caddy |
| HTTPS certificate | Required once reachable outside the LAN | Let's Encrypt via Caddy/certbot (free) | ₹0 | Set `SESSION_COOKIE_SECURE=true`, `ENABLE_HSTS=true` |
| Google Workspace / Microsoft sign-in (SSO) | One login for all staff | Local accounts (current) | Usually ₹0 if the college already has Workspace/Entra | Add an optional OAuth login that maps e-mail → `users` row |

**Rule for this project:** no feature that creates a recurring cost is added without first reporting
the service needed, why, the free alternative, free-tier limits, the eventual cost and whether it
can be postponed.

### Optional free demo hosting (not set up)
No deployment files are included on purpose. Free tiers have real limits:
* **Render (free web service):** sleeps after about 15 minutes idle, has little memory for OCR, and the
  disk is wiped on restart, so the database and uploads are lost.
* **Hugging Face Spaces (Docker, free CPU):** more memory, but storage is not persistent on the free
  tier and Spaces are public unless set private.
* **PythonAnywhere (free):** outbound internet is restricted to an allow-list, so issuer look-ups fail.

Use these, if at all, **only for a demo with synthetic certificates**, never for real student data.
Check each provider's current terms before relying on them.

---

## Configuration

All settings are optional environment variables (or a `.env` file next to `run.py`). See
`.env.example`. Common ones:

| Variable | Default | Meaning |
|---|---|---|
| `DATA_DIR` | `data` | Where the database, uploads, logs and secret key live |
| `RETENTION_DAYS` | `90` | Auto-delete batches and files after this many days |
| `KEEP_UPLOADED_FILES` | `true` | Keep uploads for side-by-side review |
| `TESSERACT_CMD` | auto | Full path to `tesseract` if it is not found automatically |
| `MAX_UPLOAD_MB` / `MAX_FILES_PER_BATCH` | `100` / `500` | Upload limits |
| `WORKER_THREADS` | `4` | Certificates checked in parallel |
| `DATABASE_URL` | SQLite in `DATA_DIR` | Future: PostgreSQL URL |

Other commands: `python run.py worker` (run the worker as a separate process),
`python run.py purge` (apply the retention rule now).

## Development
```bash
pip install -r requirements-dev.txt
ruff check .
pytest -m "not online"   # offline suite: synthetic certificates, fake network
pytest -m online         # live check against Udemy
```

## Architecture
```
run.py            local launcher (Waitress), create-admin, worker, purge
certverify/
  config.py       settings; local defaults; generated secret key
  db.py           SQLAlchemy Core schema & queries (SQLite now, PostgreSQL-ready)
  storage.py      file storage interface + local folder backend
  jobs.py         database-backed job queue, worker thread, crash recovery, re-checks
  auth.py         staff accounts, setup token, lockout, roles, activity log
  web.py          upload, results, review, previews, downloads
  engine.py       the decision pipeline -> Genuine / Fake / Needs review with evidence
  links.py        platform registry, link classification, fake-site detection
  extract.py      PDF text/links/metadata, rendering, Tesseract OCR, QR codes
  platforms/      issuer lookups: udemy.py, coursera.py
  names.py        name matching tolerant of initials, order and OCR noise
  batch.py        Google/Microsoft Forms sheets, ZIP/multi-file uploads
  reports.py      Excel / CSV / PDF reports, previews
```

## Known limitations
* **Coursera** has no public verification API. The checker reads the public verify page and its
  preview image. It has **not yet been tested against live Coursera pages** (the development
  environment could not reach coursera.org). If the page can't be read, the result is *Needs review*,
  never *Fake*.
* Other platforms get fake-site detection, but the name must be confirmed manually via the official link.
* Google Drive / OneDrive links in a sheet only work when the file is shared publicly; otherwise
  download the uploads folder as a ZIP and use *Certificate files*.
* Names taken only from file names are treated as hints: a mismatch gives *Needs review*, not *Fake*.
* Single-computer design: SQLite handles a department comfortably. For a whole university on one
  server, use the PostgreSQL upgrade.
