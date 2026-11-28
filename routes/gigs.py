"""Gig database CRUD, search, filter, pagination, and Excel export routes."""

from __future__ import annotations

import math
from pathlib import Path

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    url_for,
)

from database.db import (
    DB_FIELD_NAMES,
    bulk_delete_gigs,
    delete_gig,
    get_gig_by_id,
    get_gig_by_url,
    get_settings,
    insert_gig,
    list_distinct_industries,
    query_gigs,
    update_gig,
)
from export.excel_export import export_gigs_to_excel
from scraper.processor import SAMPLE_GIGS, normalize_gig_record, normalize_url

gigs_bp = Blueprint("gigs", __name__)


def _extract_filters_from_args() -> dict[str, str]:
    return {
        "q": request.args.get("q", "").strip(),
        "industry": request.args.get("industry", "").strip(),
        "date_from": request.args.get("date_from", "").strip(),
        "date_to": request.args.get("date_to", "").strip(),
        "min_price": request.args.get("min_price", "").strip(),
        "max_price": request.args.get("max_price", "").strip(),
    }


def _form_to_gig_dict(form_data) -> dict:
    raw = {col: form_data.get(col, "") for col in DB_FIELD_NAMES}
    return normalize_gig_record(raw)


@gigs_bp.route("/gigs", methods=["GET"])
def list_gigs():
    """List, search, filter, sort, and paginate stored gig records."""
    db_path = current_app.config["DATABASE_PATH"]
    settings = get_settings(db_path)
    filters = _extract_filters_from_args()
    sort_by = request.args.get("sort_by", "created")
    sort_dir = request.args.get("sort_dir", "desc")
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1

    page_size = settings["page_size"]
    result = query_gigs(
        db_path,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )
    total_pages = max(1, math.ceil(result["total"] / page_size))
    industries = list_distinct_industries(db_path)

    return render_template(
        "gigs.html",
        gigs=result["items"],
        total=result["total"],
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        industries=industries,
    )


@gigs_bp.route("/gigs/new", methods=["GET", "POST"])
def new_gig():
    """Manually create a new gig record."""
    db_path = current_app.config["DATABASE_PATH"]
    if request.method == "POST":
        gig_data = _form_to_gig_dict(request.form)
        if not gig_data["gig_url"]:
            flash("Gig URL is required.", "danger")
            return render_template("edit_gig.html", gig=gig_data, is_new=True), 400
        if not gig_data["gig_title"]:
            flash("Gig Title is required.", "danger")
            return render_template("edit_gig.html", gig=gig_data, is_new=True), 400
        if get_gig_by_url(db_path, gig_data["gig_url"]):
            flash("A gig with this normalized URL already exists.", "warning")
            return render_template("edit_gig.html", gig=gig_data, is_new=True), 400

        gig_id = insert_gig(db_path, gig_data)
        flash("Gig record created.", "success")
        return redirect(url_for("gigs.gig_details", gig_id=gig_id))

    return render_template("edit_gig.html", gig={}, is_new=True)


@gigs_bp.route("/gigs/seed-sample", methods=["POST"])
def seed_sample_gigs():
    """Insert built-in sample records (skipping any already present)."""
    db_path = current_app.config["DATABASE_PATH"]
    added = 0
    for sample in SAMPLE_GIGS:
        norm = normalize_gig_record(sample)
        if not get_gig_by_url(db_path, norm["gig_url"]):
            insert_gig(db_path, norm)
            added += 1
    flash(f"Loaded {added} sample gig record(s).", "success")
    return redirect(url_for("gigs.list_gigs"))


@gigs_bp.route("/gigs/<int:gig_id>", methods=["GET"])
def gig_details(gig_id: int):
    """View full details for a single gig record."""
    gig = get_gig_by_id(current_app.config["DATABASE_PATH"], gig_id)
    if gig is None:
        abort(404)

    # Prepare image items with display URLs (local static route vs web URL)
    raw_images = gig.get("gig_images") or ""
    image_items = []
    for line in raw_images.splitlines():
        line = line.strip()
        if not line:
            continue
        p = Path(line)
        if p.exists() and p.is_file():
            image_items.append({"is_local": True, "filename": p.name, "url": url_for("gigs.serve_image", filename=p.name), "raw": line})
        else:
            image_items.append({"is_local": False, "filename": "", "url": line, "raw": line})

    return render_template("gig_details.html", gig=gig, image_items=image_items)


@gigs_bp.route("/gigs/images/<path:filename>", methods=["GET"])
def serve_image(filename: str):
    """Serve a locally downloaded gig image."""
    settings = get_settings(current_app.config["DATABASE_PATH"])
    image_dir = Path(settings["image_download_dir"] or current_app.config["IMAGE_DOWNLOAD_DIR"])
    return send_from_directory(image_dir, filename)


@gigs_bp.route("/gigs/<int:gig_id>/edit", methods=["GET", "POST"])
def edit_gig(gig_id: int):
    """Edit an existing gig record."""
    db_path = current_app.config["DATABASE_PATH"]
    gig = get_gig_by_id(db_path, gig_id)
    if gig is None:
        abort(404)

    if request.method == "POST":
        updated = _form_to_gig_dict(request.form)
        if not updated["gig_url"] or not updated["gig_title"]:
            flash("Gig URL and Gig Title are required.", "danger")
            updated["id"] = gig_id
            return render_template("edit_gig.html", gig=updated, is_new=False), 400

        existing_other = get_gig_by_url(db_path, normalize_url(updated["gig_url"]))
        if existing_other and existing_other["id"] != gig_id:
            flash("Another gig already uses this normalized URL.", "warning")
            updated["id"] = gig_id
            return render_template("edit_gig.html", gig=updated, is_new=False), 400

        update_gig(db_path, gig_id, updated, mark_manually_edited=True)
        flash("Gig record updated.", "success")
        return redirect(url_for("gigs.gig_details", gig_id=gig_id))

    return render_template("edit_gig.html", gig=gig, is_new=False)


@gigs_bp.route("/gigs/<int:gig_id>/delete", methods=["POST"])
def delete_single_gig(gig_id: int):
    """Delete one gig record."""
    db_path = current_app.config["DATABASE_PATH"]
    if not delete_gig(db_path, gig_id):
        abort(404)
    flash("Gig record deleted.", "success")
    return redirect(url_for("gigs.list_gigs"))


@gigs_bp.route("/gigs/bulk-delete", methods=["POST"])
def bulk_delete():
    """Delete multiple selected gig records after backing up the SQLite database."""
    raw_ids = request.form.getlist("selected_ids")
    gig_ids: list[int] = []
    for val in raw_ids:
        try:
            gig_ids.append(int(val))
        except ValueError:
            continue

    if not gig_ids:
        flash("No gigs selected for deletion.", "warning")
        return redirect(url_for("gigs.list_gigs"))

    deleted = bulk_delete_gigs(
        current_app.config["DATABASE_PATH"],
        gig_ids,
        backup_dir=current_app.config["BACKUP_DIR"],
    )
    flash(f"Deleted {deleted} selected gig(s) (database backed up first).", "success")
    return redirect(url_for("gigs.list_gigs"))


@gigs_bp.route("/export", methods=["GET"])
def export_page():
    """Render the Excel export page with scope options."""
    db_path = current_app.config["DATABASE_PATH"]
    filters = _extract_filters_from_args()
    selected_ids_raw = request.args.get("selected_ids", "")
    selected_ids = [
        int(x) for x in selected_ids_raw.split(",") if x.strip().isdigit()
    ]
    all_count = query_gigs(db_path, page_size=None)["total"]
    filtered_count = query_gigs(db_path, filters=filters, page_size=None)["total"]
    industries = list_distinct_industries(db_path)

    return render_template(
        "export.html",
        all_count=all_count,
        filtered_count=filtered_count,
        selected_ids=selected_ids,
        filters=filters,
        industries=industries,
    )


@gigs_bp.route("/export/download", methods=["POST"])
def export_download():
    """Generate and download a formatted .xlsx workbook safely."""
    db_path = current_app.config["DATABASE_PATH"]
    settings = get_settings(db_path)
    scope = request.form.get("scope", "all")

    selected_ids: list[int] | None = None
    filters: dict[str, str] = {}

    if scope == "selected":
        selected_ids = [
            int(x) for x in request.form.getlist("selected_ids") if str(x).strip().isdigit()
        ]
        if not selected_ids:
            raw_csv = request.form.get("selected_ids_csv", "")
            selected_ids = [int(x) for x in raw_csv.split(",") if x.strip().isdigit()]
        if not selected_ids:
            flash("No records selected for export.", "warning")
            return redirect(url_for("gigs.export_page"))
    elif scope == "filtered":
        filters = {
            "q": request.form.get("q", "").strip(),
            "industry": request.form.get("industry", "").strip(),
            "date_from": request.form.get("date_from", "").strip(),
            "date_to": request.form.get("date_to", "").strip(),
            "min_price": request.form.get("min_price", "").strip(),
            "max_price": request.form.get("max_price", "").strip(),
        }

    records = query_gigs(
        db_path,
        filters=filters,
        sort_by="created",
        sort_dir="asc",
        page_size=None,
        selected_ids=selected_ids,
    )["items"]

    export_dir = Path(settings["export_dir"])
    output_path = export_gigs_to_excel(records, export_dir)

    return send_file(
        output_path,
        as_attachment=True,
        download_name=output_path.name,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
