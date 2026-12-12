# Certificate Verification System

Finds **fake online-course certificates** (Udemy, Coursera, …) submitted by students.
Built for teachers and evaluators who collect certificates in bulk, usually through
Google Forms or Microsoft Forms.

## What it catches

| Trick students use | How it is detected | Result |
|---|---|---|
| Fake "verification" website (`udemy-certificate-verify.in`, `c0ursera.net`, raw IP, look-alike Unicode) | Link domain checked against the issuer's real domains; short links (bit.ly…) are followed | **Fake** |
| Invented certificate ID | ID looked up at the issuer (Udemy's official certificate store / Coursera verify page) | **Fake** |
| Real certificate with the **name or course edited** (Photoshop, Canva, PDF editors) | Certificate read by OCR and compared with the issuer's official copy, plus a pixel comparison that pinpoints the changed area | **Fake** |
| Someone else's genuine certificate | Name on the issuer's record compared with the student's name (tolerant of initials and name order, e.g. "R. Deekshitha" = "Deekshitha Ramesh") | **Fake** |
| Certificate re-typed in an editor | Genuine Udemy PDFs are image-only; typed text and editor metadata (Canva, Word, iLovePDF…) are flagged | **Fake** / Needs review |
| Same certificate submitted by two students | Duplicate IDs within a batch and across past batches | Needs review |

The rule is **"Fake" only on hard evidence**. Anything uncertain (platform not reachable, unsupported
platform, unreadable scan) is **Needs review**, with the reason and the official link, so no student is
wrongly accused.

### Platforms
* **Automatic confirmation:** Udemy (verified against real certificates), Coursera (see limitations).
* **Fake-site detection + one-click manual check:** LinkedIn Learning, Credly (IBM / AWS / Cisco badges),
  Microsoft Learn, NPTEL / SWAYAM, edX, HackerRank, Simplilearn, Great Learning, Infosys Springboard,
  Google, AWS Skill Builder, freeCodeCamp. Add more in `certverify/links.py` (`PLATFORMS`).

## How teachers use it

1. **Form responses sheet (links).** In Google Forms: *Responses → ⋮ → Download responses (.csv)*;
   in Microsoft Forms: *Responses → Open results in Excel*. Upload the file. Name, roll number, email,
   course and link columns are detected automatically; several links per cell are fine.
2. **Certificate files.** Upload many PDFs/images, or a ZIP: Google Forms stores uploaded files in a
   Drive folder, which downloads as a ZIP. Files named the Google Forms way (`file - Student Name.pdf`)
   are matched to the student.
3. **Single check.** Paste one link and/or upload one file.

Results: a live table (filter by status, search), per-student detail pages, and downloads:
**Excel** (colour-coded, filterable, with a summary sheet), **PDF report**, **CSV**, and a **PDF per student**.

## Run it

### Docker (recommended)
```bash
docker build -t certverify .
docker run -d -p 8000:8000 -v certverify-data:/data \
  -e SECRET_KEY="$(openssl rand -hex 32)" -e ACCESS_PASSWORD="choose-a-password" certverify
```
Open http://localhost:8000. Put it behind HTTPS (nginx, Caddy or a cloud load balancer) and set
`SESSION_COOKIE_SECURE=true` and `ENABLE_HSTS=true`.

### Locally
Needs Python 3.11+ and Tesseract OCR (`sudo apt install tesseract-ocr`, or `brew install tesseract`).
```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # then edit; export the variables or use your process manager
gunicorn -c gunicorn.conf.py wsgi:app
```

### Configuration
All settings are environment variables; see `.env.example` and `certverify/config.py`.
Important ones: `SECRET_KEY`, `ACCESS_PASSWORD`, `DATABASE_PATH`, `RETENTION_DAYS` (default 30),
`MAX_UPLOAD_MB`, `MAX_FILES_PER_BATCH`, `WORKER_THREADS`.

The server needs outbound HTTPS to `udemy-certificate.s3.amazonaws.com`, `www.coursera.org`,
`drive.google.com` and common URL shorteners. It **never** contacts student-supplied unknown domains (SSRF protection).

## Development
```bash
ruff check .
pytest -m "not online"   # offline suite (synthetic certificates, fake network)
pytest -m online         # live check against Udemy
```

## Architecture
```
certverify/
  links.py       platform registry, link classification, fake-site detection
  extract.py     PDF text/links/metadata, rendering, OCR (Tesseract), QR codes
  platforms/     issuer lookups: udemy.py (official image store), coursera.py (verify page)
  names.py       name matching tolerant of initials, order and OCR noise
  engine.py      the decision pipeline -> Genuine / Fake / Needs review with evidence
  batch.py       Google/Microsoft Forms sheets, ZIP/multi-file uploads
  jobs.py        background batch processing (thread pool)
  db.py          SQLite: batches, results, registry of certificates seen
  reports.py     Excel / CSV / PDF reports
  web.py         Flask routes, login, CSRF, security headers
```
Certificate files are processed in memory and never written to disk; results are deleted after
`RETENTION_DAYS`.

## Known limitations
* **Coursera** has no public verification API. The checker reads the public verify page and its preview image;
  if Coursera changes its markup the result falls back to *Needs review* (never *Fake*). It has not yet been
  tested against live Coursera pages.
* Google Drive / OneDrive links in a sheet only work when the file is shared publicly; otherwise download the
  uploads folder as a ZIP and use *Certificate files*.
* Batches run inside the web process; a restart marks running batches as failed (upload again). For very large
  institutions, move jobs to a queue (Celery/RQ + Redis) and the database to PostgreSQL.
* Access control is a single shared password. Institution-wide deployments should add SSO (Google Workspace / Microsoft Entra ID).
