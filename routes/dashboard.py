"""Dashboard route for GigScope."""

from __future__ import annotations

from flask import Blueprint, current_app, render_template

from database.db import get_dashboard_stats

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/", methods=["GET"])
def index():
    """Render the compact V1 Dashboard with SQLite counts and latest activity."""
    stats = get_dashboard_stats(current_app.config["DATABASE_PATH"])
    return render_template("dashboard.html", stats=stats)
