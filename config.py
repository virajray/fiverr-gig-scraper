"""Application configuration for GigScope."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
DEFAULT_DB_PATH = INSTANCE_DIR / "gigscope.db"
DEFAULT_EXPORT_DIR = BASE_DIR / "output"
DEFAULT_BACKUP_DIR = BASE_DIR / "backups"
DEFAULT_IMAGE_DIR = INSTANCE_DIR / "downloaded_images"


class Config:
    """Default configuration for the local-first GigScope Flask app."""

    SECRET_KEY = os.environ.get("GIGSCOPE_SECRET_KEY") or os.urandom(32)
    DATABASE_PATH = Path(os.environ.get("GIGSCOPE_DB_PATH", str(DEFAULT_DB_PATH)))
    EXPORT_DIR = Path(os.environ.get("GIGSCOPE_EXPORT_DIR", str(DEFAULT_EXPORT_DIR)))
    BACKUP_DIR = Path(os.environ.get("GIGSCOPE_BACKUP_DIR", str(DEFAULT_BACKUP_DIR)))
    IMAGE_DOWNLOAD_DIR = Path(
        os.environ.get("GIGSCOPE_IMAGE_DIR", str(DEFAULT_IMAGE_DIR))
    )

    HOST = "127.0.0.1"
    PORT = int(os.environ.get("GIGSCOPE_PORT", "5000"))
    DEBUG = os.environ.get("GIGSCOPE_DEBUG", "0") == "1"

    # Authorized source allowlist: sample.gigscope.local is the built-in
    # local fixture source; users can add explicitly authorized hosts in Settings.
    DEFAULT_ALLOWED_HOSTS = ["sample.gigscope.local"]
    DEFAULT_PAGE_SIZE = 25
    DEFAULT_REQUEST_TIMEOUT = 10
    MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MB cap per fetched document
    MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB cap per downloaded image
    DEFAULT_DUPLICATE_POLICY = "skip"  # "skip" or "update"
