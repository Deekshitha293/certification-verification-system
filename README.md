# Certificate Verification System: B.N.M. Institute of Technology

Built for **B.N.M. Institute of Technology, Bengaluru** in BNMIT's colours and layout. Finds **fake online-course certificates** (Udemy, NPTEL / SWAYAM, Coursera, …) that students submit
through Google Forms or Microsoft Forms. It is built for teachers and evaluators who check
certificates in bulk.

**It runs on one Windows laptop or college computer at ₹0 recurring cost.** You don't need a cloud
account, a paid API, a hosted database or an AI key. Student data stays on that computer.

* [For Teachers](#for-teachers): install, start, check certificates, review, download, back up
* [For Developers](#for-developers): architecture, tests, configuration, cost and upgrade path

Screenshots (made-up students): [sign-in](docs/screenshots/login.png) ·
[dashboard](docs/screenshots/dashboard.png) · [batch results](docs/screenshots/batch-results.png) ·
[a file that is not a certificate](docs/screenshots/not-a-certificate.png) ·
[sign-in on a phone](docs/screenshots/login-mobile.png)

---

# For Teachers

## 1. Install (once, about 10 minutes, free)

1. **Install Python** (free). Open <https://www.python.org/downloads/windows/>, download the latest
   *Windows installer (64-bit)*, and run it. On the first screen, **tick "Add python.exe to PATH"**,
   then click *Install Now*.
2. **Install Tesseract OCR** (free; it reads text from images). Download the installer from
   <https://github.com/UB-Mannheim/tesseract/wiki> and keep the suggested folder. The app finds it
   on its own.
3. **Get this program.** On GitHub, click *Code → Download ZIP*, then right-click the ZIP and choose
   *Extract All…*. A folder such as `Documents\certification-verification-system` works well.
4. **Double-click `setup_windows.bat`** in that folder. It checks Python and Tesseract, installs
   what the app needs, and puts a **"Start Certificate Verifier"** shortcut on your desktop.
   Administrator rights are not needed.

> If Windows shows "Windows protected your PC", click *More info → Run anyway*. The scripts are
> plain text files that you can open in Notepad to see what they do.

## 2. Start and stop

* **Start:** double-click **Start Certificate Verifier** on the desktop (or `start.bat`). A black
  window opens and your browser shows the app at `http://127.0.0.1:8000`. **Keep the black
  window open** while you use the app. Starting it a second time just opens the browser again.
* **Stop:** close the black window, or double-click `stop.bat`.
* **First start:** a short wizard asks for your administrator account, then the department,
  academic year and how long to keep certificate files. The institution name and the BNMIT emblem
  are already filled in. Upload the official high-resolution logo under *Admin → Settings* for
  sharper printed reports.
* **Who can sign in:** only people the administrator adds under *Admin → Staff accounts*. There is
  no self sign-up. Staff see only their own batches.
* **Demo data** is switched off in this production setup. Developers can enable it with
  `ENABLE_DEMO=true`.

**Colleagues on the same college network (optional):** start `start_lan.bat` instead. The black
window then shows a second address (for example `http://192.168.1.25:8000`) that colleagues can
open with their own accounts. Admins create those accounts under *Admin → Staff accounts*.
Use this only on a trusted college network, never on public Wi-Fi. The app is never reachable
from the internet. If Windows asks about the firewall, allow **private networks** only.

**Running it for the whole department (production at BNMIT).** Use one college PC as the
server; nothing is put on the internet and it costs ₹0.

1. Pick a PC that stays on during college hours and has Python and Tesseract installed (steps above).
2. Ask the college IT team to give it a **fixed IP address** (a "DHCP reservation"), so the link
   never changes, for example `http://192.168.1.25:8000`.
3. Start it with `start_lan.bat`. To start it automatically: *Task Scheduler → Create Basic Task →
   When I log on → Start a program →* `start_lan.bat`.
4. Share that link with the staff you created accounts for. Only they can log in.
5. Take a backup every week (*Admin → Backup & restore*) and keep it on another drive.

## 3. Check certificates

**New batch** (from the dashboard):

1. Give the batch a name, for example *CSE 3rd year – NPTEL Sem 5*.
2. Add certificates in any of these ways:
   * the **form responses sheet**:
     * Google Forms: *Responses → ⋮ → Download responses (.csv)*
     * Microsoft Forms: *Open results in Excel*

     Name, roll number, e-mail, course and link columns are found automatically.
   * **certificate files**: PDFs, images, or a ZIP of the Google Forms upload folder. File names
     like `Certificate - Student Name.pdf` are matched to students.
   * **pasted lines** such as `Student Name, https://link-to-certificate`
3. Click **Start checking**, or **Save as draft** to add more files later.

For one certificate, use **Check one certificate**.

**Batch stages:** *Draft → Processing → Needs Review → Completed*. You can close the browser or
restart the computer while a batch is processing; it carries on where it stopped.

### What the results mean

| Result | Meaning |
|---|---|
| **Genuine** | The issuer's official record matches: same certificate, same student, same course. |
| **Fake** | There is hard evidence, for example a fake verification website, an ID that does not exist at the issuer, an edited name or course, or another person's certificate. |
| **Needs review** | The app could not be sure, for example because the issuer's site was down, the platform can't be checked automatically, the scan is unreadable or the name matches only partly. **This is not an accusation.** |

**Not a certificate.** If a student uploads something that isn't a certificate, the result is
*Needs review* with a **Not a certificate** tag. Examples: a selfie, a timetable screenshot, a blank
page, or a scan too blurred to read. The message tells you to ask the student for the real
certificate PDF or its verification link. It is never marked Fake for this alone.

**Sheet + files together.** If you upload the form's responses sheet **and** the ZIP of uploaded
files, each file is attached to its student's row. Matching uses the USN in the file name, or else
the respondent's name. Anything ambiguous stays a separate row, so a file is never attached to the
wrong student. A student who submitted nothing is shown as "No certificate was submitted".

The app **never marks a certificate Fake just because a website was unavailable**. Each result
shows the evidence in plain language. *Advanced details* (collapsed by default) shows file hashes,
the issuer's response, similarity scores and similar details.

### Platforms

| Platform | What the app does |
|---|---|
| **Udemy** | Automatic check against Udemy's official certificate store. Tested live. |
| **NPTEL / SWAYAM** | Reads the roll number, course code and QR/link, then fetches **only that certificate's own official link** on `nptel.ac.in` / `swayam.gov.in`. It compares roll number, name and file. If NPTEL is unreachable or no link is printed, the result is *Needs review* with the official link to check by hand. *Not yet tested against live NPTEL pages; see limitations.* |
| **Coursera** | Reads the public verify page. **Coursera verification currently requires manual review when the official page cannot be checked automatically.** Coursera results never become *Fake* automatically until the check is tested on real certificates. |
| LinkedIn Learning, Credly, Microsoft Learn, edX, HackerRank, Google, AWS … | Detects fake verification sites. You confirm the name with one click on the official link. |

### Duplicates

The **Duplicates** page shows certificates that were submitted more than once, in this batch or an
earlier one. A certificate counts as a duplicate when it has the same certificate ID, the same file,
or a visually identical image.

| Category | Typical situation | Result |
|---|---|---|
| **Duplicate submission** | The same student uploaded the same certificate twice | Information only |
| **Possible shared certificate** | Two different students submitted the same certificate | Needs review |
| **Needs review** | A student's name is missing, so ownership can't be decided | Needs review |

A duplicate is marked **Fake** only when the issuer's record clearly names a different person.

## 4. Review

Open **Reviews** (or any row in a batch). The student's upload is on the left and the official copy
on the right, with differences highlighted.

| Button | Key | Effect |
|---|---|---|
| Confirm Genuine | `G` | Your decision: genuine |
| Confirm Fake | `F` | Your decision: fake |
| Keep Needs Review | `R` | Leave it open for later |
| Check again | `C` | Re-run the check (your decision is kept) |
| Previous / Next | `P` / `N` | Move between certificates |

To overrule an automatic Genuine or Fake result, you must write a short reason. Every decision is
recorded with your name and the time.

**Finalize** a batch when you are done. This locks your decisions so they can't be changed by
accident. **Reopen** unlocks the batch if you need to.

## 5. Download

On a batch page there are exactly two downloads:

* **Excel sheet**: one row per student, sorted by USN: USN, name, email, platform, course,
  certificate ID, **Status** (colour-coded Genuine / Fake / Needs review), reason, who decided
  (Automatic or the teacher) and the verification link. A second tab, **Summary**, has the totals.
* **Summary PDF**: one A4 page (more for big classes) with the BNMIT header, the totals, one line
  per student and a *Verified by / Signature / Date* line for the HOD.

Until the batch is finalized both files say **PROVISIONAL**; after finalizing they say **FINAL**.
If a student disputes a result, open that student and use **PDF for this student**: it lists
every check that was made.

Reports show your institution name and logo. A teacher's decision always replaces the automatic result.

## 6. Your data, backups and deleting data

Everything is stored **only on this computer**, in the `data` folder inside the program folder.

* **How long certificate files are kept** (*Admin → Settings*):
  * delete when the batch is finalized
  * after 7, 30 or **90 days** (the default)
  * keep until deleted by hand

  Results and your decisions are kept after the files are deleted.
* **Delete** a batch's files, or the whole batch, from the batch page. You must confirm before
  anything is deleted.
* **Back up:** *Admin → Backup & restore → Create backup* downloads one ZIP file with all accounts,
  results, decisions, settings and the logo. You can include certificate files if you want. Keep it
  on a pen drive or in college storage.
* **Restore:** on the same page. The backup is fully checked before anything is replaced, and a
  safety copy of the current data is saved first in `data\backups`.
* **Moving to a new computer:** install there (step 1), then restore your backup.

## 7. If something goes wrong

* **"Tesseract was not found"**: install it (step 1.2) and start the app again.
* **"Port 8000 is used by another program"**: close the other program, or restart the computer.
* **The browser didn't open**: open `http://127.0.0.1:8000` yourself.
* **Run a self-check:** open a command prompt in the program folder and run
  `.venv\Scripts\python run.py check`. It lists anything that is missing.
* **Technical log for support:** `data\logs\app.log`. It contains no certificate contents.

---

# For Developers

## Run from source (any OS)

```bash
python -m venv .venv
```

```bash
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

```bash
pip install -r requirements-dev.txt
```

```bash
python run.py                    # opens the browser; --no-browser, --lan, --port N
```

Other commands:

* `python run.py stop`
* `python run.py check` (environment self-check)
* `python run.py create-admin`
* `python run.py worker` (separate worker process)

Install Tesseract with `brew install tesseract` or `sudo apt install tesseract-ocr`.
Docker (optional): `docker compose up --build`. Data is kept in `./data`, and the setup link is
printed in `docker compose logs app`.

## Tests

```bash
ruff check .
```

```bash
pytest -m "not online"   # offline: synthetic certificates, mocked network
```

```bash
pytest -m online         # live Udemy lookup (needs internet)
```

All test data is synthetic. NPTEL and Coursera tests use **mocked** issuer responses. They do
not prove that live verification works. To add real samples later, see
[`tests/fixtures/README.md`](tests/fixtures/README.md).

## Architecture

```
run.py              launcher (Waitress): serve, stop, check, create-admin, worker
setup_windows.bat   one-time Windows install; start.bat / start_lan.bat / stop.bat
certverify/
  __init__.py       app factory, startup retention, blueprints
  config.py         settings; local defaults; generated secret key
  db.py             SQLAlchemy Core schema (v3, auto-migrating) and queries
  settings.py       institution/branding/retention settings, logo handling
  storage.py        file storage interface + local folder backend
  jobs.py           DB-backed job queue, worker thread, crash recovery, retention
  auth.py           staff accounts, setup token, lockout, roles, activity log
  admin.py          first-run wizard, settings, backup/restore, demo data
  backup.py         validated backup/restore of database + logo (+ optional files)
  demo.py           synthetic demo certificates and an offline fake issuer
  web.py            dashboard, batches, review screen, duplicates, downloads
  engine.py         decision pipeline -> Genuine / Fake / Needs review with evidence
  links.py          platform registry, link classification, fake-site detection
  extract.py        PDF text/links/metadata, rendering, Tesseract OCR, QR, image hashes
  platforms/        issuer lookups: udemy.py, coursera.py, nptel.py
  names.py          name matching tolerant of initials, order and OCR noise
  batch.py          Google/Microsoft Forms sheets, ZIP/multi-file uploads
  reports.py        Excel sheet, summary PDF, per-student PDF, previews
```

**Decision rules**

* *Fake* is produced only by FAIL findings.
* Platforms whose lookup has not been tested live (`validated=False` in `links.py`: Coursera and
  NPTEL) never turn "not found" or parsed mismatches into *Fake*. These become *Needs review*.
* Issuer outages always become *Needs review*.

**Network access**

The server contacts only an allowlist of official issuer hosts (`net.py`), Google Drive for shared
files, and URL shorteners. It never opens an unknown student-supplied site.

## Configuration

Optional environment variables, or a `.env` file. See `.env.example`.

| Variable | Default | Meaning |
|---|---|---|
| `DATA_DIR` | `data` | Database, uploads, logs, backups, secret key |
| `KEEP_UPLOADED_FILES` | `true` | `false` deletes uploads right after checking |
| `TESSERACT_CMD` | auto | Full path to `tesseract` if it isn't found |
| `MAX_UPLOAD_MB` / `MAX_FILES_PER_BATCH` | `100` / `500` | Upload limits |
| `WORKER_THREADS` | `4` | Certificates checked in parallel |
| `DATABASE_URL` | SQLite in `DATA_DIR` | Future: PostgreSQL URL |

The retention period is set in the app (*Admin → Settings*), not by an environment variable.

## Privacy & security

* `data/`, `.env`, databases, logs, spreadsheets, ZIPs and reports are in `.gitignore` and are never
  committed.
* Passwords are hashed with scrypt.
* Accounts lock after repeated failures.
* Every form has CSRF protection.
* Admin-only pages are enforced on the server.
* Restore accepts only a validated backup:
  * known file names, with size and compression limits
  * matching SHA-256 hashes
  * a database that passes SQLite's integrity check
  * a supported schema version and an active administrator
* **Repository visibility:** this GitHub repository is currently **public**. Make it **private**
  before using the app with real students. This is free under *Settings → General → Change
  visibility*. The code contains no secrets.

## Cost & Infrastructure

### Current setup: ₹0

| Component | What we use | Cost |
|---|---|---|
| Language / web | Python 3.12+, Flask, Flask-WTF, Waitress | ₹0 (open source) |
| Database | SQLite (one local file) via SQLAlchemy | ₹0 |
| Files | Local `data/uploads` folder | ₹0 |
| OCR / images / PDF / QR | Tesseract, OpenCV, Pillow, pypdf, pypdfium2 | ₹0 |
| Reports | openpyxl, reportlab | ₹0 |
| Name matching | RapidFuzz | ₹0 |
| Accounts, job queue | Built in (database + worker thread) | ₹0 |
| Udemy / NPTEL / Coursera checks | The issuers' public certificate pages and files, no API key | ₹0 |
| Internet | Only for issuer lookups; offline means *Needs review* | ₹0 extra |
| Docker, GitHub, GitHub Actions | Optional; free tiers | ₹0 |
| AI / LLM APIs | **Not used** | ₹0 |

### Optional future upgrades (only with an approved budget)

None of these is needed today.

| Upgrade | Why | Free alternative | Approx. cost |
|---|---|---|---|
| PostgreSQL | Many simultaneous users on a central server | Self-hosted PostgreSQL | ₹0 self-hosted; managed ≈ $15–50/month |
| Object storage | Servers without a persistent disk | Local disk / self-hosted MinIO | ≈ $0.02/GB/month |
| College server / VPS | Access from anywhere | A college PC with `start_lan.bat` | VPS ≈ ₹400–1,500/month |
| HTTPS | Needed once the app is reachable outside the LAN | Let's Encrypt (Caddy/certbot) | ₹0 |
| Google / Microsoft sign-in | One login for staff | Local accounts | Usually ₹0 with existing Workspace/Entra |

**Rule for this project:** before adding any feature with a recurring cost, report the service,
why it is needed, the free alternative, the free-tier limits, the eventual cost and whether it can
be postponed.

## Known limitations

* **NPTEL / SWAYAM:** built from public certificate layouts, with **mocked tests only**. The
  development environment could not reach `nptel.ac.in`, and the official certificate-link format
  could not be confirmed. Live behaviour must be checked with real certificates (see
  `tests/fixtures/README.md`). Until then, unclear cases become *Needs review*.
* **Coursera:** there is no public API. The verify page parser has **not been tested against live
  Coursera pages**. Unreadable or unconfirmed pages become *Needs review*.
* **Other platforms:** fake-site detection only. The name must be confirmed manually.
* **Google Drive / OneDrive links** work only when shared publicly. Otherwise, upload the Drive
  folder as a ZIP.
* **Names taken only from file names** are hints. A mismatch gives *Needs review*, not *Fake*.
* **Windows:** the `.bat` scripts and Windows-specific code paths have been reviewed but **not yet
  run on a Windows machine**.
* **Scale:** single-computer design. SQLite comfortably handles a department.
