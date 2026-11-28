"""SQLite database helper layer for GigScope."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import Config

# Ordered 29 columns matching Section 4.1 of the GigScope Development Plan.
# Each tuple is (db_column, excel_header).
GIG_COLUMNS: list[tuple[str, str]] = [
    ("gig_url", "Gig_URL"),
    ("gig_title", "Gig_Title"),
    ("seller_username", "Seller_Username"),
    ("industry", "Industry"),
    ("service_type", "Service_Type"),
    ("metadata", "Metadata"),
    ("gig_description", "Gig_Description"),
    ("basic_price", "Basic_Price"),
    ("basic_currency", "Basic_Currency"),
    ("basic_name", "Basic_Name"),
    ("basic_description", "Basic_Description"),
    ("basic_delivery", "Basic_Delivery"),
    ("basic_features", "Basic_Features"),
    ("standard_price", "Standard_Price"),
    ("standard_currency", "Standard_Currency"),
    ("standard_name", "Standard_Name"),
    ("standard_description", "Standard_Description"),
    ("standard_delivery", "Standard_Delivery"),
    ("standard_features", "Standard_Features"),
    ("premium_price", "Premium_Price"),
    ("premium_currency", "Premium_Currency"),
    ("premium_name", "Premium_Name"),
    ("premium_description", "Premium_Description"),
    ("premium_delivery", "Premium_Delivery"),
    ("premium_features", "Premium_Features"),
    ("faqs", "FAQs"),
    ("related_tags", "Related_Tags"),
    ("total_reviews", "Total_Reviews"),
    ("average_rating", "Average_Rating"),
    ("gig_images", "Gig Image"),
    ("scraped_date", "Scraped_Date"),
]

DB_FIELD_NAMES = [col for col, _ in GIG_COLUMNS]

SORT_COLUMN_MAP = {
    "title": "gig_title",
    "date": "scraped_date",
    "reviews": "COALESCE(total_reviews, -1)",
    "price": "COALESCE(basic_price, -1)",
    "created": "id",
}


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def get_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection with Row factory and foreign keys enabled."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path | str) -> None:
    """Initialize database tables and default settings if not present."""
    schema_path = Path(__file__).resolve().parent / "schema.sql"
    schema_sql = schema_path.read_text(encoding="utf-8")
    with get_connection(db_path) as conn:
        conn.executescript(schema_sql)
        # Migrate existing database if service_type or metadata column missing
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(gigs)").fetchall()]
        if "service_type" not in cols:
            conn.execute("ALTER TABLE gigs ADD COLUMN service_type TEXT NOT NULL DEFAULT ''")
        if "metadata" not in cols:
            conn.execute("ALTER TABLE gigs ADD COLUMN metadata TEXT NOT NULL DEFAULT ''")

        defaults = {
            "export_dir": str(Config.EXPORT_DIR),
            "image_download_dir": str(Config.IMAGE_DOWNLOAD_DIR),
            "download_images": "1",
            "duplicate_policy": Config.DEFAULT_DUPLICATE_POLICY,
            "confirm_overwrite_edited": "1",
            "page_size": str(Config.DEFAULT_PAGE_SIZE),
            "request_timeout": str(Config.DEFAULT_REQUEST_TIMEOUT),
            "allow_public_urls": "1",
            "allowed_hosts": json.dumps(Config.DEFAULT_ALLOWED_HOSTS),
        }
        for key, value in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        conn.commit()


def backup_database(db_path: Path | str, backup_dir: Path | str, reason: str = "manual") -> Path | None:
    """Copy the SQLite database to a dated backup file without deleting old backups."""
    src = Path(db_path)
    if not src.exists():
        return None
    dest_dir = Path(backup_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_reason = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in reason)
    dest = dest_dir / f"gigscope_backup_{stamp}_{safe_reason}.db"
    # Use SQLite online backup API for consistency even when connections exist.
    with get_connection(src) as src_conn:
        dest_conn = sqlite3.connect(str(dest))
        try:
            src_conn.backup(dest_conn)
        finally:
            dest_conn.close()
    return dest


def get_settings(db_path: Path | str) -> dict[str, Any]:
    """Read all application settings as a typed dictionary."""
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
    raw = {row["key"]: row["value"] for row in rows}

    try:
        allowed_hosts = json.loads(raw.get("allowed_hosts", "[]"))
        if not isinstance(allowed_hosts, list):
            allowed_hosts = list(Config.DEFAULT_ALLOWED_HOSTS)
    except (json.JSONDecodeError, TypeError):
        allowed_hosts = list(Config.DEFAULT_ALLOWED_HOSTS)

    return {
        "export_dir": raw.get("export_dir", str(Config.EXPORT_DIR)),
        "image_download_dir": raw.get("image_download_dir", str(Config.IMAGE_DOWNLOAD_DIR)),
        "download_images": raw.get("download_images", "0") == "1",
        "duplicate_policy": raw.get("duplicate_policy", Config.DEFAULT_DUPLICATE_POLICY),
        "confirm_overwrite_edited": raw.get("confirm_overwrite_edited", "1") == "1",
        "page_size": max(5, min(200, int(raw.get("page_size", Config.DEFAULT_PAGE_SIZE)))),
        "request_timeout": max(2, min(60, int(raw.get("request_timeout", Config.DEFAULT_REQUEST_TIMEOUT)))),
        "allow_public_urls": raw.get("allow_public_urls", "1") == "1",
        "allowed_hosts": [str(h).strip().lower() for h in allowed_hosts if str(h).strip()],
    }


def update_settings(db_path: Path | str, updates: dict[str, Any]) -> None:
    """Persist application settings inside a transaction."""
    serialized: dict[str, str] = {}
    for key, val in updates.items():
        if key == "allowed_hosts":
            serialized[key] = json.dumps(val)
        elif isinstance(val, bool):
            serialized[key] = "1" if val else "0"
        else:
            serialized[key] = str(val)

    with get_connection(db_path) as conn:
        for key, value in serialized.items():
            conn.execute(
                """
                INSERT INTO app_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
        conn.commit()


def get_gig_by_url(db_path: Path | str, normalized_url: str) -> dict[str, Any] | None:
    """Return a single gig record matching normalized gig_url, or None."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM gigs WHERE gig_url = ?", (normalized_url,)
        ).fetchone()
    return dict(row) if row else None


def get_gig_by_id(db_path: Path | str, gig_id: int) -> dict[str, Any] | None:
    """Return a single gig record by primary key ID, or None."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM gigs WHERE id = ?", (gig_id,)).fetchone()
    return dict(row) if row else None


def insert_gig(db_path: Path | str, gig_data: dict[str, Any]) -> int:
    """Insert a new gig record and commit immediately. Returns new row ID."""
    now = utc_now_iso()
    values = [gig_data.get(col) for col in DB_FIELD_NAMES]
    if not gig_data.get("scraped_date"):
        idx = DB_FIELD_NAMES.index("scraped_date")
        values[idx] = now

    placeholders = ", ".join(["?"] * len(DB_FIELD_NAMES))
    columns_sql = ", ".join(DB_FIELD_NAMES)
    sql = f"""
        INSERT INTO gigs ({columns_sql}, is_manually_edited, created_at, updated_at)
        VALUES ({placeholders}, ?, ?, ?)
    """
    is_edited = 1 if gig_data.get("is_manually_edited") else 0
    with get_connection(db_path) as conn:
        cursor = conn.execute(sql, (*values, is_edited, now, now))
        conn.commit()
        return int(cursor.lastrowid)


def update_gig(
    db_path: Path | str,
    gig_id: int,
    gig_data: dict[str, Any],
    mark_manually_edited: bool = True,
) -> bool:
    """Update an existing gig record inside a transaction."""
    now = utc_now_iso()
    set_clauses = [f"{col} = ?" for col in DB_FIELD_NAMES]
    values = [gig_data.get(col) for col in DB_FIELD_NAMES]
    set_clauses.append("updated_at = ?")
    values.append(now)
    if mark_manually_edited:
        set_clauses.append("is_manually_edited = 1")

    sql = f"UPDATE gigs SET {', '.join(set_clauses)} WHERE id = ?"
    values.append(gig_id)
    with get_connection(db_path) as conn:
        cursor = conn.execute(sql, values)
        conn.commit()
        return cursor.rowcount > 0


def upsert_collected_gig(
    db_path: Path | str,
    gig_data: dict[str, Any],
    duplicate_policy: str = "skip",
    allow_overwrite_edited: bool = False,
    backup_dir: Path | str | None = None,
) -> tuple[str, int | None, str]:
    """
    Save a collected gig immediately.

    Returns (status, gig_id, message) where status is one of:
    'completed', 'updated', 'duplicate'.
    """
    existing = get_gig_by_url(db_path, gig_data["gig_url"])
    if existing is None:
        new_id = insert_gig(db_path, gig_data)
        return "completed", new_id, "Saved new gig record."

    if duplicate_policy != "update":
        return "duplicate", existing["id"], "Duplicate URL skipped."

    if existing.get("is_manually_edited") and not allow_overwrite_edited:
        return (
            "duplicate",
            existing["id"],
            "Skipped update: record was manually edited (confirmation required).",
        )

    if backup_dir is not None:
        backup_database(db_path, backup_dir, reason="pre_duplicate_update")

    update_gig(
        db_path,
        existing["id"],
        gig_data,
        mark_manually_edited=bool(existing.get("is_manually_edited")),
    )
    return "updated", existing["id"], "Updated existing gig record."


def delete_gig(db_path: Path | str, gig_id: int) -> bool:
    """Delete a single gig record by ID."""
    with get_connection(db_path) as conn:
        cursor = conn.execute("DELETE FROM gigs WHERE id = ?", (gig_id,))
        conn.commit()
        return cursor.rowcount > 0


def bulk_delete_gigs(
    db_path: Path | str, gig_ids: list[int], backup_dir: Path | str | None = None
) -> int:
    """Back up the database and delete selected gig IDs in a transaction."""
    if not gig_ids:
        return 0
    if backup_dir is not None:
        backup_database(db_path, backup_dir, reason="pre_bulk_delete")

    placeholders = ", ".join(["?"] * len(gig_ids))
    with get_connection(db_path) as conn:
        cursor = conn.execute(f"DELETE FROM gigs WHERE id IN ({placeholders})", gig_ids)
        conn.commit()
        return cursor.rowcount


def _build_filter_clause(filters: dict[str, Any]) -> tuple[str, list[Any]]:
    """Build parameterized WHERE clause for search and filters."""
    clauses: list[str] = []
    params: list[Any] = []

    search = (filters.get("q") or "").strip()
    if search:
        like = f"%{search}%"
        clauses.append("(gig_title LIKE ? OR seller_username LIKE ? OR gig_url LIKE ?)")
        params.extend([like, like, like])

    industry = (filters.get("industry") or "").strip()
    if industry:
        clauses.append("industry = ?")
        params.append(industry)

    date_from = (filters.get("date_from") or "").strip()
    if date_from:
        clauses.append("substr(scraped_date, 1, 10) >= ?")
        params.append(date_from)

    date_to = (filters.get("date_to") or "").strip()
    if date_to:
        clauses.append("substr(scraped_date, 1, 10) <= ?")
        params.append(date_to)

    min_price = filters.get("min_price")
    if min_price not in (None, ""):
        try:
            clauses.append("basic_price >= ?")
            params.append(float(min_price))
        except ValueError:
            pass

    max_price = filters.get("max_price")
    if max_price not in (None, ""):
        try:
            clauses.append("basic_price <= ?")
            params.append(float(max_price))
        except ValueError:
            pass

    if not clauses:
        return "", []
    return "WHERE " + " AND ".join(clauses), params


def query_gigs(
    db_path: Path | str,
    filters: dict[str, Any] | None = None,
    sort_by: str = "created",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int | None = 25,
    selected_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Query gigs with search, filtering, sorting, and optional pagination."""
    filters = filters or {}
    if selected_ids:
        placeholders = ", ".join(["?"] * len(selected_ids))
        where_sql = f"WHERE id IN ({placeholders})"
        params: list[Any] = list(selected_ids)
    else:
        where_sql, params = _build_filter_clause(filters)

    order_expr = SORT_COLUMN_MAP.get(sort_by, "id")
    direction = "ASC" if str(sort_dir).lower() == "asc" else "DESC"

    with get_connection(db_path) as conn:
        total = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM gigs {where_sql}", params
        ).fetchone()["cnt"]

        sql = f"SELECT * FROM gigs {where_sql} ORDER BY {order_expr} {direction}, id DESC"
        query_params = list(params)
        if page_size is not None:
            offset = max(0, (max(1, page) - 1) * page_size)
            sql += " LIMIT ? OFFSET ?"
            query_params.extend([page_size, offset])

        rows = conn.execute(sql, query_params).fetchall()

    return {
        "items": [dict(r) for r in rows],
        "total": int(total),
        "page": max(1, page),
        "page_size": page_size,
    }


def list_distinct_industries(db_path: Path | str) -> list[str]:
    """Return sorted non-empty industries present in the database."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT industry FROM gigs WHERE industry != '' ORDER BY industry ASC"
        ).fetchall()
    return [row["industry"] for row in rows]


def create_collection_run(db_path: Path | str, total_count: int) -> int:
    """Insert a new collection run record and return its ID."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO collection_runs (started_at, status, total_count)
            VALUES (?, 'running', ?)
            """,
            (now, total_count),
        )
        conn.commit()
        return int(cur.lastrowid)


def finish_collection_run(
    db_path: Path | str,
    run_id: int,
    status: str,
    processed_count: int,
    success_count: int,
    failed_count: int,
    duplicate_count: int,
    outcome_summary: str,
) -> None:
    """Update a collection run record with final counts and status."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE collection_runs
            SET finished_at = ?, status = ?, processed_count = ?,
                success_count = ?, failed_count = ?, duplicate_count = ?,
                outcome_summary = ?
            WHERE id = ?
            """,
            (
                now,
                status,
                processed_count,
                success_count,
                failed_count,
                duplicate_count,
                outcome_summary,
                run_id,
            ),
        )
        conn.commit()


def get_dashboard_stats(db_path: Path | str) -> dict[str, Any]:
    """Fetch summary counts, recent additions, and latest collection run for Dashboard."""
    with get_connection(db_path) as conn:
        total_gigs = conn.execute("SELECT COUNT(*) AS cnt FROM gigs").fetchone()["cnt"]
        recent_gigs = conn.execute(
            "SELECT id, gig_title, seller_username, industry, basic_price, basic_currency, scraped_date "
            "FROM gigs ORDER BY id DESC LIMIT 5"
        ).fetchall()
        latest_run = conn.execute(
            "SELECT * FROM collection_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        totals = conn.execute(
            "SELECT COALESCE(SUM(success_count), 0) AS total_success, "
            "COALESCE(SUM(failed_count), 0) AS total_failed, "
            "MAX(COALESCE(finished_at, started_at)) AS last_activity "
            "FROM collection_runs"
        ).fetchone()

    return {
        "total_gigs": int(total_gigs),
        "recent_gigs": [dict(r) for r in recent_gigs],
        "latest_run": dict(latest_run) if latest_run else None,
        "total_success": int(totals["total_success"]) if totals else 0,
        "total_failed": int(totals["total_failed"]) if totals else 0,
        "last_activity": totals["last_activity"] if totals else None,
    }
