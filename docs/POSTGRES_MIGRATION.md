# PostgreSQL migration: design, procedure and test report

Date: 2026-12-20. Branch: `claude/postgres-migration`.
All test data is **synthetic**. No real student data was used or migrated.

## 1. Summary

| | Before | After |
|---|---|---|
| Database | SQLite only (WAL file in `data/`) | **PostgreSQL 16** when `DATABASE_URL` is set; SQLite otherwise (single laptop, rollback path) |
| Code | SQLAlchemy Core | Same SQLAlchemy Core code, dialect-neutral; driver `psycopg[binary]` 3.3.10 |
| Schema | 7 tables, schema v3 | Same 7 tables, columns, keys, foreign keys, indexes; schema v3 |
| Job claiming | Conditional `UPDATE` | `SELECT … FOR UPDATE SKIP LOCKED` + conditional `UPDATE` + worker-checked `finish_job` |
| Review / finalize | Read-modify-write | Batch row locked (`FOR UPDATE` / `FOR SHARE`) in one transaction |
| Backup format | SQLite file inside the ZIP (format 1) | Per-table JSON + SHA-256 manifest (format 2), any database; format 1 still restores |
| Migration | — | `run.py migrate-db` / `migrate_to_postgres.bat`: backup → validate → copy → verify → report |
| Windows set-up | `setup_windows.bat` | + `setup_postgres.bat` (database, limited account, `.env`), `migrate_to_postgres.bat` |
| Cost | ₹0 | ₹0 (self-hosted PostgreSQL on the same PC; no cloud, no paid service) |

The frontend was not redesigned. The only visible changes are messages: a review refused on a
finalized batch, and a generic "cannot be backed up from this screen" for in-memory databases.

## 2. The seven tables (unchanged)

`meta`, `settings`, `users`, `jobs`, `items`, `registry`, `audit_log`. Every column, primary key,
foreign key (`jobs.created_by → users`, `jobs.finalized_by → users`, `items.job_id → jobs`,
`items.reviewed_by → users`, `registry.job_id → jobs`, `audit_log.user_id → users`), unique
constraint and index is defined once in `certverify/db.py` and created identically on both
databases by `metadata.create_all`.

Design decisions, kept deliberately portable:

* **Timestamps stay ISO-8601 UTC text.** They are byte-identical on both databases and sort
  correctly. That keeps backups and checksums dialect-independent. Converting to `timestamptz` was
  possible but adds risk for no functional gain at this scale.
* **Verification results stay JSON text** (`Text`), not `jsonb`. The evidence JSON is checksummed
  and shown exactly as produced. The one JSON search (`"duplicates": [{`) is a `LIKE` that works
  identically on both.
* **PostgreSQL rejects NUL characters** in text; SQLite accepts them. The `SafeString`/`SafeText`
  column types strip `\x00` on the way in, on both databases, so behaviour is identical.
* **Collation `C`**: `setup-postgres` creates the database with `LC_COLLATE 'C'`, the same
  byte-order sorting as SQLite, so lists sort the same after migration.
* **Ids**: `users`, `registry` and `audit_log` use serial ids. After copying explicit ids,
  `setval(pg_get_serial_sequence(...))` moves each sequence past the highest id. The tests check
  that new rows get new ids after a migration and after a restore.

## 3. What changed for SQLite-specific code

| SQLite-specific item | PostgreSQL-compatible replacement |
|---|---|
| `PRAGMA journal_mode=WAL`, `busy_timeout`, `foreign_keys` | Applied only on SQLite connections; PostgreSQL uses a connection pool (`DB_POOL_SIZE`, default 10, `max_overflow` 20, `pool_pre_ping`, `pool_recycle` 1800 s, 10 s connect timeout) |
| `INSERT OR REPLACE` style settings save | Dialect `insert().on_conflict_do_update()` (an atomic upsert on both) |
| Schema creation/upgrade on start | One transaction under `pg_advisory_xact_lock`, so two processes starting together cannot race |
| Job claim (`UPDATE … WHERE status=…`) | `FOR UPDATE SKIP LOCKED` on PostgreSQL, plus the conditional `UPDATE` guard on both |
| `finish_job` | Only the worker that holds the lease may finish; a crashed worker that comes back is refused |
| Worker id = host + pid | host + pid + random suffix (two services on one host never share an id) |
| Draft upload numbering | Batch row locked; the starting index is re-checked inside the transaction |
| Review, re-check, finalize | `set_review` / `mark_for_recheck` / `finalize_job` lock the batch row in one transaction; review on a finalized batch is refused |
| Backup = copy the SQLite file | Dialect-neutral per-table export (`transfer.py`), REPEATABLE READ snapshot on PostgreSQL |
| Restore = replace the file | `LOCK TABLE … ACCESS EXCLUSIVE`, delete + insert + read-back verification in **one transaction** |

## 4. Migration procedure

On the department PC (Windows):

1. Install PostgreSQL 16 (official EDB installer from postgresql.org, ₹0).
2. `setup_postgres.bat`: it creates the database `certverify` (UTF-8, collation C) and the
   account `certverify_app`. The account is not a superuser and cannot create databases or roles;
   `PUBLIC` is revoked on the database. The script gives the account a 32-character random password
   and writes `DATABASE_URL` to `.env` (file mode 600 where supported; `.env` is in `.gitignore`).
   The `postgres` superuser password is asked for once and **never stored**. A re-run is safe: it
   keeps the data and renews the app password.
3. `migrate_to_postgres.bat` (= `run.py stop` then `run.py migrate-db`):
   1. Refuses if the app is running, if the source is the target, or if the target already has
      data. Nothing is ever overwritten.
   2. **Backs up the SQLite file** with SQLite's backup API to
      `data/backups/pre-migration-<time>.sqlite3`. The copy is a single self-contained file, saved
      with a `.sha256` file and checked with `PRAGMA integrity_check`.
   3. Reads the data **from that verified copy**. The original file is not opened again.
   4. Validates every value: types, lengths, NOT NULL, duplicate keys, unique e-mails, foreign
      keys and an active administrator. Safe repairs are applied and reported: an orphan
      *optional* reference is cleared, NUL characters are stripped, and older schemas get default
      values for missing columns. Anything unsafe stops the migration (e.g. items whose batch is
      missing).
   5. Copies all 7 tables **in one transaction**, then reads them back inside the same transaction
      and compares the row counts and SHA-256 of every table. On any difference the whole copy is
      rolled back.
   6. After the commit, it checks the relationships again (0 orphans), the id sequences, the
      administrators, and that the original file's SHA-256 is unchanged.
   7. Writes `migration-report-<time>.txt` and `.json` (passwords shown as `***`).
4. Start the app. `run.py check` shows `[OK] Database: PostgreSQL - postgresql+psycopg://certverify_app:***@…`.

### Rollback

* **During the migration:** automatic. Any error rolls back the target transaction, and the
  original SQLite file was never changed.
* **After the migration:** put `#` in front of `DATABASE_URL` in `.env` and restart. The app uses
  the original SQLite file exactly as it was. If you also want the work done on PostgreSQL since
  then, make a backup in the app (*Admin → Backup & restore*) before switching back, then restore it
  afterwards. Backups move freely between the two databases. Alternatively, run
  `python run.py migrate-db --source <postgres-url> --target sqlite:///data/new.db`, which is
  covered by a test.
* **If the SQLite file itself was lost:** copy `data/backups/pre-migration-<time>.sqlite3` to
  `data/certverify.db` and check it against its `.sha256` file.

## 5. Test results

Environment: Linux container, Python 3.13, SQLAlchemy 2.1.10, psycopg 3.3.10, PostgreSQL 16.15
(local cluster). Test databases are created per test (`cvtest_<random>`) and dropped afterwards.

| Suite | SQLite | PostgreSQL 16 |
|---|---|---|
| Full test suite (`pytest`, including the live Udemy lookup) | **143 passed** | **143 passed** |
| `ruff check .` | clean | — |
| Baseline before the change (on PostgreSQL) | — | 118 passed, 4 failed (SQLite-only backup/CLI code) |

New tests (all run on both databases):

**Concurrency** (`tests/test_concurrency.py`, 8 tests, run three times on each database, no flakes)

* 12 threads race to claim one job: exactly one wins.
* 8 teachers × 5 batches × 4 certificates, with 3 workers: every one of the 160 certificates is
  checked exactly once, and no batch is processed twice.
* Crashed worker: its lease expires and another worker finishes the batch, keeping the results
  already saved. The crashed worker's late `finish_job` is refused.
* Lease renewal during a long batch (no takeover while the worker is alive).
* Parallel uploads into one draft get distinct numbers with matching files.
* Finalize and review racing: no review lands on a finalized batch.
* Two admins saving settings at once (upsert, no duplicate-key error).
* A failed batch creation leaves nothing behind (transaction rollback).

**Mutation check.** Removing `SKIP LOCKED` together with the conditional guard, the draft
`expected_start` check and the draft lock made 3 concurrency tests fail. The tests do detect the
race conditions they are meant to catch.

**Migration** (`tests/test_migration.py`, 9 tests)

* An exact copy of every table, with the original file unchanged (SHA-256). The backup copy is
  verified and self-contained.
* Refuses a target that has data. A second run is safe.
* A failure half-way (an injected insert error) rolls back completely, and a re-run then works.
* A verification mismatch (an injected wrong read-back) rolls back.
* An older schema (v2) with NUL characters and an orphan `reviewed_by` is upgraded and repaired,
  and the repairs are reported.
* Items whose batch is missing are refused.
* Rollback path: PostgreSQL → SQLite copy.
* The CLI `migrate-db` end to end.

**Backup / restore** (`tests/test_workflow.py`)

* Round trip, with ids continuing after a restore.
* Each of these damages is rejected with nothing changed: wrong checksum, unexpected file, no
  administrator, wrong type, missing table, wrong row count, too-long value.
* A restore that fails half-way changes nothing.
* Old format-1 (SQLite file) backups still restore, into either database.

**Browser end-to-end (Playwright, Chromium) against PostgreSQL**, with a password-protected
(`scram-sha-256`) server and the app signed in as the limited `certverify_app` account created by
`setup-postgres`. All 19 checks passed, with no browser errors and no HTTP 5xx:

* first-run setup needs the token; the administrator and settings are created
* the Google-Form batch (6 synthetic students) is processed by the background worker
* overriding an automatic *Fake* without a reason is refused; with a reason the review is saved
* the batch is finalized; the decision form disappears; a forged review POST (valid session and
  CSRF token) is refused by the server
* checked in PostgreSQL afterwards: the review row (`REVIEW`, reviewer, note), the finalized batch
  (`finalized_by`), and the audit entries `review_set` and `batch_finalized`. The Excel sheet shows
  the teacher's decision.
* the Excel sheet (download) and the summary PDF (40 KB) are produced; a backup ZIP is created
* a staff account is created; a wrong password is refused; the staff member signs in
* staff get 403 on `/backup`, `/staff`, `/audit` and `/settings`, and 404 on the HOD's batch
* a signed-out user is sent to the login page

The first version of this browser script had two checks that always passed. The database check
showed that the review had not been saved: the script had overridden a *Fake* result without the
required reason, and the app correctly refused it. The script was then fixed so every check
asserts a real outcome, and the numbers above come from that strict run.

**Verification results are identical**: the same 6 synthetic certificates gave the same verdict
on SQLite and PostgreSQL (2 Fake, 4 Needs review).

**Migration end to end:**

* `run.py migrate-db` copied a real-format SQLite database (created through the UI) into a fresh
  PostgreSQL database: meta 1, settings 6, users 1, jobs 1, items 6, registry 5, audit_log 6. Every
  table matched, with 0 orphans and the sequences OK.
* The original file's SHA-256 was unchanged. A second run was refused with nothing changed.
* The app on the migrated database: the HOD signed in with the old password and saw the batch with
  all 6 results and the audit log.
* A format-2 backup restored through the *Restore* screen on PostgreSQL, with a safety copy saved
  first.

**`setup-postgres`** was run against the password-protected server:

* it created a role with no superuser, createdb or createrole rights
* it created a database with UTF-8 and collation C
* it created 7 tables and wrote `.env` with mode 600
* running it again renewed the password and kept the data
* `run.py check` reported PostgreSQL with the password hidden; a check of an unreachable server
  explains the problem without printing the password (tested)

**CI**: the job `test` (SQLite) is unchanged, and the branch ruleset requires it. A new job
`test-postgres` runs the whole suite against a `postgres:16` service container.

## 6. Limitations (honest)

* **The Windows scripts were not run on Windows.** `setup_postgres.bat` and
  `migrate_to_postgres.bat` are checked by a test: ASCII, CRLF, and calling existing commands. The
  Python they run was tested on Linux. Try them on the department PC with synthetic data first.
* **Your real database was not migrated here.** The real SQLite file is on your PC. Run
  `migrate_to_postgres.bat` there. It backs up first and never changes the original.
* **Backups and migration hold all rows in memory.** That is fine for a department (thousands of
  certificates, a few MB). A very large installation would need a streaming export.
* **Uploaded certificate files stay in `data/uploads`** on disk. Only the database moved. Keep the
  `data` folder when moving.
* **Timestamps are text, not `timestamptz`.** This is deliberate (see section 2). Date queries in
  external tools need a cast.
* **SQLite fallback is still one writer at a time.** It is fine for one laptop. Use PostgreSQL for a
  shared server.
* **No HTTPS on the LAN.** PostgreSQL listens on `127.0.0.1` by default; keep it that way.
* The test PostgreSQL cluster ran with `fsync=off` to speed up tests. This affects only the tests,
  not the production setting.
* **NPTEL and Coursera** live behaviour is unchanged by this work and is still validated only with
  mocks.
