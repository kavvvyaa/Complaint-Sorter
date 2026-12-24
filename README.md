# Complaint Sorter

A Python + React Ink terminal application that reads a complaint CSV at runtime, classifies each complaint with **Google Gemini** into **HOSTEL**, **FEES**, **EXAMS**, or **OTHER**, sends **one digest email per category** to the matching authority through [Resend](https://resend.com), and records every sent digest as a boxed table in a date-and-input-named log file.

Complaints already present in the logs are skipped before the AI is called, so re-running the same CSV (or a later CSV containing the same complaint) normally never sends duplicates. Entering a previously processed file in the UI asks before resending all complaints in that file; the CLI equivalent is `--resend`.

## Requirements

- Python 3.10 or newer
- Node.js 20 or newer (for the Ink terminal UI; the Python CLI still works on its own)
- A Resend account, API key, and verified sending domain
- A Google Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)

## Setup

1. Create and activate a virtual environment (Windows PowerShell):

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   On macOS/Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. Install the Python dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Create your local `.env` from the example:

   ```powershell
   Copy-Item .env.example .env
   ```

   Then fill in the values. Use the real addresses of your institution's authorities. Never commit `.env`.

4. Verify the sending domain in Resend and use an address on that domain in `SENDER_MAIL`.

5. Install the UI dependencies from the project root (optional, for the Ink terminal UI):

   ```bash
   npm install
   ```

   Use `npm run typecheck` to type-check the UI sources in `ui/src`.

## `.env` configuration

| Variable | Purpose |
| --- | --- |
| `RESEND_API_KEY` | Resend API key |
| `SENDER_MAIL` | Sender address, for example `Complaints Desk <complaints@yourcollege.edu>` |
| `HOSTEL_MAIL` | Recipient for `HOSTEL` complaints |
| `ACCOUNT_SECTION_MAIL` | Recipient for `FEES` complaints |
| `EXAM_CELL_MAIL` | Recipient for `EXAMS` complaints |
| `OTHERS_MAIL` | Recipient for `OTHER` complaints |
| `GEMINI_API_KEY` | Google Gemini API key (optional; rule-based fallback if empty) |
| `GEMINI_MODEL` | Optional; defaults to `gemini-3.5-flash` |

Each authority variable can contain one address or multiple comma-separated addresses:

```dotenv
HOSTEL_MAIL=hostel@yourcollege.edu, warden@yourcollege.edu
```

## Running the Ink terminal UI

Install dependencies once from the project root with `npm install`, then start the UI:

Process a CSV with the interactive UI (`✉ COMPLAINT SORTER` heading, complaint file prompt, processing progress, and results showing total complaints, category counts, per-category email status, and an overall message):

```bash
npm start
```

You can pass the CSV directly:

```bash
npm start -- --file complaints/complaint1.csv
```

The UI first inspects the CSV with `main.py --inspect`. If the filename already appears in the logs, it asks:

```text
This file was already processed. Resend all N complaints? (y/N)
```

Press `y` to resend all unique complaints in that file as fresh category digests (exact duplicates within the file are still skipped), or `N`/Enter to cancel. Pressing `n` shows a **previously processed** panel first: total complaints, per-category counts, recipient addresses, and when each digest was sent. Resends use new idempotency keys; already-logged complaint rows are never written to a log twice, so resending an unchanged file sends the emails again without appending new boxes. Retrying a category whose earlier email failed still logs its rows once it succeeds.

View the boxed logs in a colored terminal viewer (`☰ SORTED COMPLAINT LOG` heading):

```bash
npm run logs
```

The viewer opens a selector listing every `.log` file in `logs\` with its box count. Use the arrow keys to move and `Enter` to open a file, or `q` to quit. Inside a file use `p`/`n` or the left/right arrow keys to move between digest boxes, and `b` or `Esc` to return to the file list. The status line shows `Box N of M · file · input · recipient`; table text (headers, data rows, and wrapped continuation lines) renders white while box borders and metadata keep accent colors.

Pass `--file` to open a specific log file, or pass an input complaint filename to open the first log containing that input:

```bash
npm run logs -- --file 2026-12-23-complaint1.log
npm run logs -- --file complaints/complaint1.csv
```

The main UI launches `main.py --events --file <csv>` (adding internal `--resend` after confirmation) using the project virtualenv Python (override with `PYTHON_BIN` if needed) and renders the newline-delimited JSON events it prints.

## Running the Python CLI (fallback)

```powershell
.\.venv\Scripts\python.exe main.py
.\.venv\Scripts\python.exe main.py complaints\complaint1.csv
.\.venv\Scripts\python.exe main.py --file complaints\complaint1.csv
```

Machine-readable event mode (one JSON object per line on stdout):

```powershell
.\.venv\Scripts\python.exe main.py --events --file complaints\complaint1.csv
```

Resend all unique complaints in a previously processed file (bypasses the cross-run duplicate check; in-file duplicates are still skipped):

```powershell
.\.venv\Scripts\python.exe main.py --resend --file complaints\complaint1.csv
```

Inspect a CSV without loading configuration or sending anything (prints JSON with `total`, `invalid`, and `already_logged`):

```powershell
.\.venv\Scripts\python.exe main.py --inspect --file complaints\complaint1.csv
```

Inspect parsed logs as JSON:

```powershell
.\.venv\Scripts\python.exe main.py --logs-json
```

## How it works

1. **Read** — the CSV is parsed with flexible column aliases (`Timestamp`, `YOUR NAME`, `what is your complaint ?`, `where is your complaint?`, `course`, plus common variants). Rows missing the complaint text or location are reported as invalid. Source files are never modified.
2. **Duplicate check** — each complaint gets a fingerprint from the normalized name, complaint text, location, and course (submission time and row number are ignored). Fingerprints are loaded from every boxed table in `logs/*.log`. Already-logged complaints are skipped before the AI call.
3. **Classify** — all new complaints for a run are sent to Gemini together in one batch request with a strict JSON schema, so processing stays fast (the request has a hard 2.5-second cap). The model returns one result per complaint:

   ```json
   {"results": [{"index": 1, "category": "HOSTEL", "summary": "Fan in room 204 is not working."}]}
   ```

   Only the complaint text, subject, and location are sent to Gemini (never name or email). The output is validated; if Gemini fails, times out, returns invalid JSON, or omits a complaint, the affected complaints immediately fall back to the rule-based classifier instead of delaying the run. Category mapping:

   | AI category | Internal routing key | Recipient env var | Log / email label |
   | --- | --- | --- | --- |
   | `HOSTEL` | `hostel` | `HOSTEL_MAIL` | `HOSTEL` |
   | `FEES` | `account_section` | `ACCOUNT_SECTION_MAIL` | `FEES` |
   | `EXAMS` | `exam_cell` | `EXAM_CELL_MAIL` | `EXAMS` |
   | `OTHER` | `other` | `OTHERS_MAIL` | `OTHER` |

4. **Digest emails** — all new complaints in one category are combined into a single boxed digest email (HTML + plain-text fallback). The header contains only the category heading (`HOSTEL COMPLAINTS`, `ACCOUNT SECTION COMPLAINTS`, `EXAM CELL COMPLAINTS`, or `OTHER COMPLAINTS`) and a subtitle such as `2 new complaints | 23 Dec 2026, 8:53 PM` using the digest send time; the old HTML eyebrow (`EXAMS · Complaint Digest`) is removed. Cards show, in order: `Complaint N`, student name, complaint timestamp formatted like `23 Dec 2026, 5:02 PM` (faded grey in HTML, local clock time with `GMT+5:30` dropped; the line is omitted when missing), `Course`, the full `Complaint` message, `Location` **only for HOSTEL digests**, and a stable `Complaint ID` (`CMP-` plus the first 8 uppercase hex characters of the complaint fingerprint; identical across files and resends). The log table still records `Location` for every category. The email closes with the review request, `Regards,`, `Complaint Cell`, and a faded grey system footer in HTML. Student email addresses, AI summaries, greeting text, and `Reply-To` are not included. User content is HTML-escaped. Emails are sent in category order: `HOSTEL`, `FEES`, `EXAMS`, `OTHER`.
5. **Logging** — after Resend accepts a digest, a boxed table is appended to `logs/YYYY-MM-DD-<input-file-stem>.log` with one box per category. Each complaint CSV therefore gets its own date-named log file (for example `logs/2026-12-24-complaint1.log` and `logs/2026-12-24-complaint2.log`), while older `YYYY-MM-DD.log` files remain readable. Before appending, rows whose fingerprint/Complaint ID already exists in any log are dropped; if no new rows remain, no box is appended. Each box has a caption with the input filename, header metadata (`CATEGORY`, `Recipient`, `Sent`, `Skipped`, `Sent at`), a leading `Complaint ID` column, and the original input columns `Timestamp`, `YOUR NAME`, `what is your complaint ?`, `where is your complaint?`, `course`. Continuation lines leave the Complaint ID cell blank. The complaint `Timestamp` is normalized to `23 Dec 2026, 5:02 PM` (raw CSV values are kept for processing; dedupe ignores the timestamp). Long cells wrap without truncation. Failed digests are not logged and are retried on the next run. Logs are written as UTF-8 with a BOM and square corners so plain `cat` displays them correctly on Windows; Python reads them with `utf-8-sig` and the Ink viewer strips the BOM.
6. **Sorted output** — per-category CSVs and `invalid_rows.csv` are written to `sorted/`.

## Log format

```text
┌─ complaint1.csv ──────────────────────────────────────────────────────┐
│ CATEGORY  : HOSTEL                                                    │
│ Recipient : hostel@yourcollege.edu                                    │
│ Sent      : 2                                                         │
│ Skipped   : 0                                                         │
│ Sent at   : 23 Dec 2026, 8:53 PM                                       │
├──────────────┬────────────────────────┬────────────┬──────────────────┤
│ Complaint ID │ Timestamp              │ YOUR NAME  │ ...              │
├──────────────┼────────────────────────┼────────────┼──────────────────┤
│ CMP-5A2EEA8D │ 23 Dec 2026, 5:02 PM   │ Ritik ...  │ ...              │
└──────────────┴────────────────────────┴────────────┴──────────────────┘
```

Log readers remain compatible with older rounded-corner boxes and boxes whose first column was `#`; new boxes always use square corners, UTF-8 BOM, `Complaint ID`, and a `Sent at` line recording when the digest email was sent. Duplicate detection still uses the normalized complaint fields (name, complaint, location, course), not the ID, timestamp, or row number.

`main.py --inspect` also reports earlier log details for the file as `history`: total previously emailed, email count, last send time, and per-category counts, recipients, and send times.

Logs, sorted outputs, complaint data, and `.env` are excluded from Git by `.gitignore`.

## Project layout

```text
complaint_sorter/
  ai.py           Gemini structured-output client, validation, fallback
  classifier.py   Category mappings and rule-based fallback classifier
  config.py       .env loading and validation
  exporter.py     Sorted per-category CSV reports
  fingerprint.py  Shared duplicate-detection fingerprint and stable Complaint ID helpers
  log_store.py    Boxed table renderer, parser, and log store
  mailer.py       Category digest email builder and Resend client
  processor.py    Orchestration: dedupe -> AI -> digest send -> log (and resend mode)
  reader.py       Flexible complaint CSV reader
  timefmt.py      Shared date/time formatting for digest emails and logs
main.py           Command-line entry point (+ --events / --logs-json / --inspect / --resend)
package.json      Root npm scripts and UI dependencies (npm start / npm run logs / npm run typecheck)
ui/               React Ink terminal UI sources and tsconfig
tests/            Pytest suite (uses fake mailer and fake AI; no network)
logs/             Date- and input-named boxed log files (gitignored)
sorted/           Generated sorted CSV reports (gitignored)
complaints/       Input complaint CSVs (gitignored)
```

## Tests

```bash
.\.venv\Scripts\python.exe -m pytest -q
```

Tests never send real email or call Gemini; the mailer and AI client are replaced with deterministic fakes.
