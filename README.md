# GigScope (V1)

A lightweight, local-first Python + Flask web application for collecting, managing, and exporting gig research data.

**Core principle:** One gig = one database record = one Excel row (29 documented columns).

---

## Prerequisites

- **Python 3.10+** (verify with `python --version`)
- **pip** (included with standard Python installations)
- **Git** (optional, if cloning the repository)

No external database server, Node.js build step, Redis, Docker, or paid API is required.

---

## Setup From Scratch

### 1. Open the project folder

```bash
cd "path/to/fiverr gig scraper"
```

### 2. Create a virtual environment

**Windows (PowerShell or Command Prompt):**
```powershell
python -m venv .venv
```

**macOS / Linux:**
```bash
python3 -m venv .venv
```

### 3. Activate the virtual environment

**Windows (PowerShell):**
```powershell
.\.venv\Scripts\Activate.ps1
```
> **Note:** If PowerShell blocks script execution (`UnauthorizedAccess`), you can either run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or run commands directly using `.\.venv\Scripts\python.exe` without activating.

**Windows (Command Prompt):**
```cmd
.venv\Scripts\activate.bat
```

**macOS / Linux:**
```bash
source .venv/bin/activate
```

### 4. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If you plan to run the test suite, also install `pytest`:
```bash
pip install pytest
```

---

## Running the Application

Start the local Flask server:

```bash
python app.py
```

By default, GigScope binds to `127.0.0.1` on port `5000` with debug mode off:

- Open **http://127.0.0.1:5000** in your browser.
- On first startup, GigScope automatically creates `instance/gigscope.db`, `output/`, and `backups/`.

### Optional Environment Variables

| Variable | Default | Description |
|---|---|---|
| `GIGSCOPE_PORT` | `5000` | Port for the local server |
| `GIGSCOPE_DEBUG` | `0` | Set to `1` to enable Flask debug mode during development |
| `GIGSCOPE_SECRET_KEY` | Random per run | Set a fixed secret key if you want sessions to persist across restarts |
| `GIGSCOPE_DB_PATH` | `instance/gigscope.db` | Custom SQLite database path |
| `GIGSCOPE_EXPORT_DIR` | `output/` | Custom default `.xlsx` export directory |
| `GIGSCOPE_BACKUP_DIR` | `backups/` | Custom SQLite backup directory |

---

## Quick Start Walkthrough

1. **Test Collection**: Go to **New Collection**, click **Insert Sample URLs** (which populates `https://sample.gigscope.local/...` URLs), and click **Start Collection**.
2. **Browse & Manage**: Open **Gig Database** to search, filter, sort, view details, edit, or delete records. You can also click **Load Sample Data** or **New Gig** to add records manually.
3. **Export to Excel**: Open **Excel Export** (or use **Export Selected** / **Export Filtered** from the table) to download a formatted `.xlsx` workbook with 29 columns and one row per gig.
4. **Settings & Backups**: Open **Settings** to configure export/image directories, duplicate handling (`skip` or `update`), page size, request timeout, authorized source allowlist, and manual SQLite backups.

---

## Running Tests

```bash
python -m pytest -v
```

---

## Project Structure

```text
GigScope/
├── app.py                  # Flask app factory & entry point
├── config.py               # Default configuration & paths
├── requirements.txt        # Python dependencies
├── database/
│   ├── db.py               # SQLite helpers, CRUD, search/filter, backups
│   └── schema.sql          # gigs, app_settings, collection_runs schema
├── scraper/
│   ├── collector.py        # Source adapters & single-job CollectionManager
│   ├── parser.py           # Authorized HTML/JSON-LD parser
│   └── processor.py        # URL normalization, SSRF/allowlist validation, cleaning
├── export/
│   └── excel_export.py     # OpenPyXL 29-column single-worksheet exporter
├── routes/
│   ├── dashboard.py        # GET /
│   ├── collection.py       # /collection, /collection/start, /collection/status, /collection/retry
│   ├── gigs.py             # /gigs CRUD, bulk delete, /export, /export/download
│   └── settings.py         # /settings, /settings/backup
├── templates/              # Bootstrap 5 Jinja2 templates
├── static/                 # Custom CSS and JavaScript
├── tests/
│   └── test_gigscope.py    # Functional, security, and export tests
├── instance/               # Local SQLite database (gitignored)
├── output/                 # Generated .xlsx exports (gitignored)
└── backups/                # Dated SQLite backups (gitignored)
```
    