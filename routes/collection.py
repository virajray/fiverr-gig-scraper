"""URL collection routes for GigScope."""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from database.db import get_settings

collection_bp = Blueprint("collection", __name__)


def _get_manager():
    return current_app.extensions["collection_manager"]


@collection_bp.route("/collection", methods=["GET", "POST"])
def collection_page():
    """Render the New Collection page and handle standard form submission."""
    manager = _get_manager()
    settings = get_settings(current_app.config["DATABASE_PATH"])

    if request.method == "POST":
        raw_text = request.form.get("urls", "")
        allow_overwrite = request.form.get("allow_overwrite_edited") == "1"
        urls = [line.strip() for line in raw_text.splitlines() if line.strip()]
        started, message = manager.start_job(urls, allow_overwrite_edited=allow_overwrite)
        flash(message, "success" if started else "warning")
        return redirect(url_for("collection.collection_page"))

    job_status = manager.get_status()
    return render_template(
        "collection.html",
        job_status=job_status,
        allowed_hosts=settings["allowed_hosts"],
        allow_public_urls=settings["allow_public_urls"],
        duplicate_policy=settings["duplicate_policy"],
    )


@collection_bp.route("/collection/start", methods=["POST"])
def start_collection():
    """Start a collection job via JSON or form request."""
    manager = _get_manager()
    if request.is_json:
        payload = request.get_json(silent=True) or {}
        raw_text = payload.get("urls", "")
        allow_overwrite = bool(payload.get("allow_overwrite_edited", False))
    else:
        raw_text = request.form.get("urls", "")
        allow_overwrite = request.form.get("allow_overwrite_edited") == "1"

    urls = (
        raw_text
        if isinstance(raw_text, list)
        else [line.strip() for line in str(raw_text).splitlines() if line.strip()]
    )
    started, message = manager.start_job(urls, allow_overwrite_edited=allow_overwrite)
    status_code = 200 if started else 400
    return jsonify({"started": started, "message": message, "state": manager.get_status()}), status_code


@collection_bp.route("/collection/status", methods=["GET"])
def collection_status():
    """Return current in-memory job progress as JSON."""
    return jsonify(_get_manager().get_status())


@collection_bp.route("/collection/retry", methods=["POST"])
def retry_failed():
    """Retry only failed URLs from the most recent collection job."""
    manager = _get_manager()
    state = manager.get_status()
    failed_urls = [
        item["raw_url"] for item in state.get("items", []) if item.get("status") == "failed"
    ]
    if not failed_urls:
        flash("No failed URLs to retry.", "info")
        return redirect(url_for("collection.collection_page"))

    started, message = manager.start_job(failed_urls)
    flash(message, "success" if started else "warning")
    return redirect(url_for("collection.collection_page"))
