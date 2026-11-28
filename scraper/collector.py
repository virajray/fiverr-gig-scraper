"""Authorized source adapters and single-job collection manager for GigScope."""

from __future__ import annotations

import hashlib
import ipaddress
import mimetypes
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

from config import Config
from database.db import (
    create_collection_run,
    finish_collection_run,
    get_gig_by_url,
    get_settings,
    upsert_collected_gig,
    utc_now_iso,
)
from scraper.parser import parse_authorized_html
from scraper.processor import (
    SAMPLE_GIGS,
    normalize_gig_record,
    normalize_url,
    validate_url_against_allowlist,
)


class CollectionError(Exception):
    """Raised when an authorized source fails to fetch or parse a URL."""


class SourceAdapter(ABC):
    """Interface for authorized gig data sources."""

    @abstractmethod
    def supports(self, normalized_url: str) -> bool:
        """Return True if this adapter handles the given URL."""

    @abstractmethod
    def fetch_and_parse(
        self, normalized_url: str, timeout: int = 10
    ) -> dict[str, Any]:
        """Fetch and return a normalized 29-field gig record."""


class SampleSourceAdapter(SourceAdapter):
    """Built-in local fixture adapter for sample.gigscope.local URLs."""

    def __init__(self) -> None:
        self._by_url = {
            normalize_url(item["gig_url"]): item for item in SAMPLE_GIGS
        }

    def supports(self, normalized_url: str) -> bool:
        return (urlparse(normalized_url).hostname or "").lower() == "sample.gigscope.local"

    def fetch_and_parse(
        self, normalized_url: str, timeout: int = 10
    ) -> dict[str, Any]:
        item = self._by_url.get(normalized_url)
        if item is None:
            raise CollectionError(
                f"Sample record not found for '{normalized_url}'."
            )
        record = normalize_gig_record(item)
        record["scraped_date"] = utc_now_iso()
        return record


def download_gig_images(
    image_refs: str,
    image_dir: Path | str,
    allowed_hosts: list[str],
    allow_public_urls: bool = True,
    timeout: int = 10,
) -> str:
    """
    Download image URLs and return local saved file paths separated by line breaks.
    If an item is already a local path or cannot be downloaded, keep it gracefully.
    """
    if not image_refs:
        return ""

    dest_dir = Path(image_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    lines = [ln.strip() for ln in image_refs.splitlines() if ln.strip()]
    saved_paths: list[str] = []

    for img_url in lines:
        if not img_url.startswith(("http://", "https://")):
            saved_paths.append(img_url)
            continue

        ok, validated_url, err = validate_url_against_allowlist(
            img_url,
            allowed_hosts,
            resolve_dns=True,
            allow_public_urls=allow_public_urls,
        )
        if not ok:
            saved_paths.append(img_url)
            continue

        try:
            resp = requests.get(
                validated_url,
                headers={"User-Agent": "GigScope/1.0 (Local Research Tool)"},
                timeout=(timeout, timeout),
                stream=True,
            )
            if resp.status_code != 200:
                saved_paths.append(img_url)
                resp.close()
                continue

            content_type = resp.headers.get("Content-Type", "").split(";")[0].strip()
            ext = mimetypes.guess_extension(content_type) or ""
            if not ext:
                parsed_path = urlparse(img_url).path
                suffix = Path(parsed_path).suffix.lower()
                ext = suffix if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp") else ".jpg"

            url_hash = hashlib.sha256(img_url.encode("utf-8")).hexdigest()[:16]
            local_filename = f"img_{url_hash}{ext}"
            file_path = dest_dir / local_filename

            if not file_path.exists():
                total_bytes = 0
                with open(file_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=16384):
                        if not chunk:
                            continue
                        total_bytes += len(chunk)
                        if total_bytes > Config.MAX_IMAGE_BYTES:
                            break
                        f.write(chunk)
            resp.close()

            if file_path.exists() and file_path.stat().st_size > 0:
                saved_paths.append(str(file_path))
            else:
                saved_paths.append(img_url)
        except Exception:
            saved_paths.append(img_url)

    return "\n".join(saved_paths)


class AuthorizedHttpSourceAdapter(SourceAdapter):
    """HTTP adapter for live public/allowlisted sources with SSRF protection."""

    MAX_REDIRECTS = 3

    def __init__(self, allowed_hosts: list[str], allow_public_urls: bool = True) -> None:
        self.allowed_hosts = [h.strip().lower() for h in allowed_hosts if h.strip()]
        self.allow_public_urls = allow_public_urls

    def supports(self, normalized_url: str) -> bool:
        host = (urlparse(normalized_url).hostname or "").lower()
        if host == "sample.gigscope.local":
            return False
        return self.allow_public_urls or "*" in self.allowed_hosts or host in self.allowed_hosts

    def fetch_and_parse(
        self, normalized_url: str, timeout: int = 10
    ) -> dict[str, Any]:
        current_url = normalized_url
        headers = {
            "User-Agent": "GigScope/1.0 (Local Research Tool)",
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        }

        for _ in range(self.MAX_REDIRECTS + 1):
            ok, validated_url, err = validate_url_against_allowlist(
                current_url,
                self.allowed_hosts,
                resolve_dns=True,
                allow_public_urls=self.allow_public_urls,
            )
            if not ok:
                raise CollectionError(err)

            try:
                resp = requests.get(
                    validated_url,
                    headers=headers,
                    timeout=(timeout, timeout),
                    allow_redirects=False,
                    stream=True,
                )
            except requests.RequestException as exc:
                raise CollectionError(f"Request error: {exc}") from exc

            if resp.is_redirect or resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location")
                resp.close()
                if not location:
                    raise CollectionError("Redirect response missing Location header.")
                current_url = urljoin(validated_url, location)
                continue

            try:
                if resp.status_code >= 400:
                    raise CollectionError(f"HTTP {resp.status_code} returned by source.")

                chunks: list[bytes] = []
                total_bytes = 0
                for chunk in resp.iter_content(chunk_size=16384):
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > Config.MAX_RESPONSE_BYTES:
                        raise CollectionError(
                            "Response exceeded maximum allowed size limit."
                        )
                    chunks.append(chunk)

                encoding = resp.encoding or "utf-8"
                body = b"".join(chunks).decode(encoding, errors="replace")
            finally:
                resp.close()

            return parse_authorized_html(body, normalized_url)

        raise CollectionError("Exceeded maximum allowed redirects.")


class CollectionManager:
    """Manages a single active background collection job and in-memory status."""

    def __init__(self, db_path: Path | str, backup_dir: Path | str) -> None:
        self.db_path = Path(db_path)
        self.backup_dir = Path(backup_dir)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {
            "active": False,
            "run_id": None,
            "status": "idle",
            "total": 0,
            "processed": 0,
            "successful": 0,
            "failed": 0,
            "duplicates": 0,
            "remaining": 0,
            "items": [],
            "error": "",
        }

    def get_status(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of the current collection job."""
        with self._lock:
            return {
                **self._state,
                "items": [dict(item) for item in self._state["items"]],
            }

    def start_job(
        self,
        raw_urls: list[str],
        allow_overwrite_edited: bool = False,
        custom_adapters: list[SourceAdapter] | None = None,
    ) -> tuple[bool, str]:
        """Start a new collection job if none is currently running."""
        cleaned_urls = [u.strip() for u in raw_urls if u.strip()]
        if not cleaned_urls:
            return False, "Please enter at least one URL."

        with self._lock:
            if self._state["active"]:
                return (
                    False,
                    "A collection job is already running. Wait for it to finish.",
                )

            run_id = create_collection_run(self.db_path, len(cleaned_urls))
            items = [
                {
                    "index": idx,
                    "raw_url": url,
                    "normalized_url": "",
                    "status": "pending",
                    "message": "Queued",
                    "gig_id": None,
                }
                for idx, url in enumerate(cleaned_urls)
            ]
            self._state = {
                "active": True,
                "run_id": run_id,
                "status": "running",
                "total": len(cleaned_urls),
                "processed": 0,
                "successful": 0,
                "failed": 0,
                "duplicates": 0,
                "remaining": len(cleaned_urls),
                "items": items,
                "error": "",
            }

        self._thread = threading.Thread(
            target=self._run_worker,
            args=(run_id, allow_overwrite_edited, custom_adapters),
            daemon=True,
        )
        self._thread.start()
        return True, "Collection job started."

    def wait_for_completion(self, timeout: float = 10.0) -> None:
        """Wait for the active worker thread to finish (useful in tests)."""
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _run_worker(
        self,
        run_id: int,
        allow_overwrite_edited: bool,
        custom_adapters: list[SourceAdapter] | None,
    ) -> None:
        settings = get_settings(self.db_path)
        allowed_hosts = settings["allowed_hosts"]
        allow_public_urls = settings["allow_public_urls"]
        download_images = settings["download_images"]
        image_dir = settings["image_download_dir"] or Config.IMAGE_DOWNLOAD_DIR
        timeout = settings["request_timeout"]
        duplicate_policy = settings["duplicate_policy"]

        adapters: list[SourceAdapter] = list(custom_adapters or [])
        adapters.extend(
            [
                SampleSourceAdapter(),
                AuthorizedHttpSourceAdapter(allowed_hosts, allow_public_urls=allow_public_urls),
            ]
        )

        seen_in_batch: set[str] = set()

        try:
            with self._lock:
                total = self._state["total"]

            for idx in range(total):
                with self._lock:
                    raw_url = self._state["items"][idx]["raw_url"]
                    self._state["items"][idx]["status"] = "processing"
                    self._state["items"][idx]["message"] = "Validating..."

                ok, norm_url, err = validate_url_against_allowlist(
                    raw_url,
                    allowed_hosts,
                    resolve_dns=(custom_adapters is None),
                    allow_public_urls=allow_public_urls,
                )
                if not ok:
                    self._record_item_result(idx, norm_url, "failed", err, None)
                    continue

                if norm_url in seen_in_batch:
                    self._record_item_result(
                        idx,
                        norm_url,
                        "duplicate",
                        "Duplicate URL within submitted batch.",
                        None,
                    )
                    continue
                seen_in_batch.add(norm_url)

                # Skip outbound request when duplicate policy is 'skip' and record already exists.
                existing = get_gig_by_url(self.db_path, norm_url)
                if existing is not None and duplicate_policy != "update":
                    self._record_item_result(
                        idx,
                        norm_url,
                        "duplicate",
                        "Duplicate URL already exists in database.",
                        existing["id"],
                    )
                    continue

                with self._lock:
                    self._state["items"][idx]["normalized_url"] = norm_url
                    self._state["items"][idx]["message"] = "Collecting from source..."

                adapter = next((a for a in adapters if a.supports(norm_url)), None)
                if adapter is None:
                    self._record_item_result(
                        idx,
                        norm_url,
                        "failed",
                        "No authorized adapter configured for this host.",
                        None,
                    )
                    continue

                try:
                    record = adapter.fetch_and_parse(norm_url, timeout=timeout)
                    if download_images and record.get("gig_images"):
                        record["gig_images"] = download_gig_images(
                            record["gig_images"],
                            image_dir=image_dir,
                            allowed_hosts=allowed_hosts,
                            allow_public_urls=allow_public_urls,
                            timeout=timeout,
                        )
                    status, gig_id, msg = upsert_collected_gig(
                        self.db_path,
                        record,
                        duplicate_policy=duplicate_policy,
                        allow_overwrite_edited=allow_overwrite_edited,
                        backup_dir=self.backup_dir,
                    )
                    self._record_item_result(idx, norm_url, status, msg, gig_id)
                except CollectionError as exc:
                    self._record_item_result(idx, norm_url, "failed", str(exc), None)
                except Exception as exc:  # Defensive catch so thread never crashes silently
                    self._record_item_result(
                        idx, norm_url, "failed", f"Unexpected error: {exc}", None
                    )

            with self._lock:
                self._state["active"] = False
                self._state["status"] = "completed"
                summary = (
                    f"Processed {self._state['processed']}/{self._state['total']}: "
                    f"{self._state['successful']} saved, "
                    f"{self._state['duplicates']} duplicates, "
                    f"{self._state['failed']} failed."
                )
                finish_collection_run(
                    self.db_path,
                    run_id,
                    "completed",
                    self._state["processed"],
                    self._state["successful"],
                    self._state["failed"],
                    self._state["duplicates"],
                    summary,
                )
        except Exception as exc:
            with self._lock:
                self._state["active"] = False
                self._state["status"] = "error"
                self._state["error"] = str(exc)
                finish_collection_run(
                    self.db_path,
                    run_id,
                    "error",
                    self._state["processed"],
                    self._state["successful"],
                    self._state["failed"],
                    self._state["duplicates"],
                    f"Job error: {exc}",
                )

    def _record_item_result(
        self,
        idx: int,
        norm_url: str,
        status: str,
        message: str,
        gig_id: int | None,
    ) -> None:
        with self._lock:
            item = self._state["items"][idx]
            item["normalized_url"] = norm_url
            item["status"] = status
            item["message"] = message
            item["gig_id"] = gig_id

            self._state["processed"] += 1
            self._state["remaining"] = max(
                0, self._state["total"] - self._state["processed"]
            )
            if status in ("completed", "updated"):
                self._state["successful"] += 1
            elif status == "duplicate":
                self._state["duplicates"] += 1
            elif status == "failed":
                self._state["failed"] += 1
