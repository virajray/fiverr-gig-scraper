"""HTML/JSON-LD parser for authorized gig source pages."""

from __future__ import annotations

import json
from typing import Any

from bs4 import BeautifulSoup

from scraper.processor import normalize_gig_record


def parse_authorized_html(html: str, source_url: str) -> dict[str, Any]:
    """
    Parse an authorized gig HTML page into a normalized 29-field gig record.

    Supports:
    1. Embedded <script type="application/ld+json"> or <script id="gigscope-data" type="application/json">
    2. Standard semantic HTML / OpenGraph fallback tags
    Missing fields remain blank/None; industry is never inferred.
    """
    soup = BeautifulSoup(html, "html.parser")
    raw: dict[str, Any] = {"gig_url": source_url}

    # 1. Explicit GigScope JSON payload if provided by an authorized endpoint.
    explicit_script = soup.find("script", attrs={"id": "gigscope-data", "type": "application/json"})
    if explicit_script and explicit_script.string:
        try:
            payload = json.loads(explicit_script.string)
            if isinstance(payload, dict):
                raw.update(payload)
                raw["gig_url"] = source_url
                return normalize_gig_record(raw)
        except json.JSONDecodeError:
            pass

    # 2. JSON-LD Product/Service fallback
    for ld_script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        if not ld_script.string:
            continue
        try:
            ld = json.loads(ld_script.string)
        except json.JSONDecodeError:
            continue
        if isinstance(ld, list) and ld:
            ld = ld[0]
        if isinstance(ld, dict):
            raw.setdefault("gig_title", ld.get("name", ""))
            raw.setdefault("gig_description", ld.get("description", ""))
            if isinstance(ld.get("author"), dict):
                raw.setdefault("seller_username", ld["author"].get("name", ""))
            if isinstance(ld.get("aggregateRating"), dict):
                raw.setdefault("average_rating", ld["aggregateRating"].get("ratingValue"))
                raw.setdefault("total_reviews", ld["aggregateRating"].get("reviewCount"))

    # 3. HTML / Meta fallback
    if not raw.get("gig_title"):
        h1 = soup.find("h1")
        if h1:
            raw["gig_title"] = h1.get_text(" ", strip=True)
        elif soup.title:
            raw["gig_title"] = soup.title.get_text(" ", strip=True)

    if not raw.get("gig_description"):
        meta_desc = soup.find("meta", attrs={"name": "description"})
        if meta_desc and meta_desc.get("content"):
            raw["gig_description"] = meta_desc["content"]

    return normalize_gig_record(raw)
