"""Settings and backup routes for GigScope."""

from __future__ import annotations

from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from database.db import backup_database, get_settings, update_settings

settings_bp = Blueprint("settings", __name__)


@settings_bp.route("/settings", methods=["GET", "POST"])
def settings_page():
    """Read and update minimal application settings."""
    db_path = current_app.config["DATABASE_PATH"]

    if request.method == "POST":
        export_dir = request.form.get("export_dir", "").strip()
        image_dir = request.form.get("image_download_dir", "").strip()
        download_images = request.form.get("download_images") == "1"
        duplicate_policy = request.form.get("duplicate_policy", "skip").strip()
        if duplicate_policy not in ("skip", "update"):
            duplicate_policy = "skip"
        confirm_overwrite = request.form.get("confirm_overwrite_edited") == "1"

        try:
            page_size = max(5, min(200, int(request.form.get("page_size", 25))))
        except ValueError:
            page_size = 25

        try:
            request_timeout = max(
                2, min(60, int(request.form.get("request_timeout", 10)))
            )
        except ValueError:
            request_timeout = 10

        raw_hosts = request.form.get("allowed_hosts", "")
        allowed_hosts = [
            h.strip().lower() for h in raw_hosts.splitlines() if h.strip()
        ]
        if "sample.gigscope.local" not in allowed_hosts:
            allowed_hosts.insert(0, "sample.gigscope.local")
        allow_public_urls = request.form.get("allow_public_urls") == "1"

        if not export_dir:
            flash("Export directory cannot be empty.", "danger")
            return redirect(url_for("settings.settings_page"))

        update_settings(
            db_path,
            {
                "export_dir": str(Path(export_dir)),
                "image_download_dir": str(Path(image_dir)) if image_dir else "",
                "download_images": download_images,
                "duplicate_policy": duplicate_policy,
                "confirm_overwrite_edited": confirm_overwrite,
                "page_size": page_size,
                "request_timeout": request_timeout,
                "allow_public_urls": allow_public_urls,
                "allowed_hosts": allowed_hosts,
            },
        )
        flash("Settings saved.", "success")
        return redirect(url_for("settings.settings_page"))

    settings = get_settings(db_path)
    backup_dir = Path(current_app.config["BACKUP_DIR"])
    backups = []
    if backup_dir.exists():
        backups = sorted(
            [p.name for p in backup_dir.glob("gigscope_backup_*.db")],
            reverse=True,
        )[:10]

    return render_template("settings.html", settings=settings, backups=backups)


@settings_bp.route("/settings/backup", methods=["POST"])
def manual_backup():
    """Create a dated SQLite backup file."""
    backup_path = backup_database(
        current_app.config["DATABASE_PATH"],
        current_app.config["BACKUP_DIR"],
        reason="manual",
    )
    if backup_path:
        flash(f"Backup created: {backup_path.name}", "success")
    else:
        flash("Database file not found to back up.", "warning")
    return redirect(url_for("settings.settings_page"))
