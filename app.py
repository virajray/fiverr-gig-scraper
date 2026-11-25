"""GigScope Flask application entry point."""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

from flask import Flask, abort, request, session

from config import Config
from database.db import init_db
from routes.collection import collection_bp
from routes.dashboard import dashboard_bp
from routes.gigs import gigs_bp
from routes.settings import settings_bp
from scraper.collector import CollectionManager


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the GigScope Flask application."""
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    # Ensure required local directories exist (never served statically).
    Path(app.config["DATABASE_PATH"]).parent.mkdir(parents=True, exist_ok=True)
    Path(app.config["EXPORT_DIR"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["BACKUP_DIR"]).mkdir(parents=True, exist_ok=True)

    init_db(app.config["DATABASE_PATH"])
    app.extensions["collection_manager"] = CollectionManager(
        app.config["DATABASE_PATH"],
        app.config["BACKUP_DIR"],
    )

    def get_csrf_token() -> str:
        if "_csrf_token" not in session:
            session["_csrf_token"] = secrets.token_urlsafe(32)
        return session["_csrf_token"]

    app.jinja_env.globals["csrf_token"] = get_csrf_token

    @app.before_request
    def verify_csrf_token():
        if app.config.get("CSRF_DISABLED_FOR_TESTS"):
            return
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            expected = session.get("_csrf_token")
            provided = request.form.get("csrf_token") or request.headers.get(
                "X-CSRFToken"
            )
            if not expected or not provided or not secrets.compare_digest(
                str(expected), str(provided)
            ):
                abort(403, description="Invalid or missing CSRF token.")

    app.register_blueprint(dashboard_bp)
    app.register_blueprint(collection_bp)
    app.register_blueprint(gigs_bp)
    app.register_blueprint(settings_bp)

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(
        host=application.config["HOST"],
        port=application.config["PORT"],
        debug=application.config["DEBUG"],
    )
