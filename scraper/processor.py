"""URL normalization, validation, and gig field cleaning utilities."""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from database.db import DB_FIELD_NAMES, utc_now_iso

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "source",
}


def normalize_url(raw_url: str) -> str:
    """
    Normalize a URL consistently before duplicate checks:
    - Strip whitespace
    - Lowercase scheme and hostname
    - Remove default ports (:80, :443)
    - Remove fragment (#...)
    - Strip common tracking query parameters and sort remaining query params
    - Strip trailing slash on non-root paths
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    port = parsed.port

    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{hostname}:{port}"
    else:
        netloc = hostname

    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in TRACKING_PARAMS
    ]
    query = urlencode(sorted(filtered_qs))

    return urlunparse((scheme, netloc, path, "", query, ""))


def validate_url_against_allowlist(
    raw_url: str,
    allowed_hosts: list[str],
    resolve_dns: bool = True,
    allow_public_urls: bool = False,
) -> tuple[bool, str, str]:
    """
    Validate URL syntax, scheme, host allowlist (unless allow_public_urls=True),
    and SSRF IP safety.

    Returns (is_valid, normalized_url, error_message).
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return False, "", "URL is empty."

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        return False, "", "Only http:// and https:// URLs are supported."

    if parsed.hostname is None:
        return False, "", "URL is missing a valid hostname."

    if parsed.username or parsed.password:
        return False, "", "URLs with embedded credentials are not allowed."

    host = parsed.hostname.lower()
    normalized_allowlist = {h.strip().lower() for h in allowed_hosts if h.strip()}
    if not allow_public_urls and "*" not in normalized_allowlist and host not in normalized_allowlist:
        return (
            False,
            "",
            f"Host '{host}' is not in the configured authorized source allowlist.",
        )

    # Built-in local sample fixture host does not make outbound network requests.
    if host == "sample.gigscope.local":
        return True, normalize_url(cleaned), ""

    if is_ip_disallowed(host):
        return False, "", f"Host '{host}' resolves to a restricted/private IP address."

    if resolve_dns:
        ok, err = check_dns_ssrf(host)
        if not ok:
            return False, "", err

    return True, normalize_url(cleaned), ""


NAT64_PREFIX = ipaddress.IPv6Network("64:ff9b::/96")


def is_ip_disallowed(host_or_ip: str) -> bool:
    """Return True if host_or_ip is a literal private, loopback, link-local, or reserved IP."""
    try:
        ip_obj = ipaddress.ip_address(host_or_ip)
    except ValueError:
        return False

    # Unwrap IPv4-mapped IPv6 (::ffff:0:0/96) and NAT64 (64:ff9b::/96) addresses
    # so public IPv4 hosts on DNS64/NAT64 networks are not falsely blocked.
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        elif ip_obj in NAT64_PREFIX:
            ip_obj = ipaddress.IPv4Address(int(ip_obj) & 0xFFFFFFFF)

    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def check_dns_ssrf(hostname: str) -> tuple[bool, str]:
    """Resolve hostname and ensure no returned IP is private/local/reserved."""
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        return False, f"DNS resolution failed for '{hostname}': {exc}"

    for info in infos:
        ip_str = info[4][0]
        if is_ip_disallowed(ip_str):
            return (
                False,
                f"Blocked SSRF: '{hostname}' resolved to restricted IP {ip_str}.",
            )
    return True, ""


def clean_multiline_text(value: Any) -> str:
    """
    Normalize whitespace and line breaks while preserving full descriptions,
    paragraphs, and bullet points without truncating text.
    """
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    # Collapse runs of 3+ blank lines to at most 2 newlines (paragraph break).
    normalized = "\n".join(lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def clean_single_line(value: Any) -> str:
    """Collapse internal whitespace into single spaces."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def parse_price_and_currency(
    raw_price: Any, raw_currency: Any = None
) -> tuple[float | None, str]:
    """Extract numeric price and currency code separately."""
    currency = clean_single_line(raw_currency).upper()
    if raw_price is None or raw_price == "":
        return None, currency

    if isinstance(raw_price, (int, float)):
        return float(raw_price), currency

    text = str(raw_price).strip()
    if not currency:
        symbol_map = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "A$": "AUD", "C$": "CAD"}
        for sym, code in symbol_map.items():
            if sym in text:
                currency = code
                break
        if not currency:
            code_match = re.search(r"\b([A-Z]{3})\b", text.upper())
            if code_match:
                currency = code_match.group(1)

    num_match = re.search(r"(\d+(?:,\d{3})*(?:\.\d+)?)", text)
    if not num_match:
        return None, currency
    try:
        return float(num_match.group(1).replace(",", "")), currency
    except ValueError:
        return None, currency


def parse_int_or_none(value: Any) -> int | None:
    """Parse an integer safely, returning None when blank or invalid."""
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    match = re.search(r"\d+", str(value).replace(",", ""))
    if not match:
        return None
    try:
        return int(match.group(0))
    except ValueError:
        return None


def parse_float_or_none(value: Any) -> float | None:
    """Parse a float safely, returning None when blank or invalid."""
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"\d+(?:\.\d+)?", str(value).replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def format_faqs(faqs_input: Any) -> str:
    """Format FAQs as readable 'Q1: ... / A1: ...' pairs separated by line breaks."""
    if not faqs_input:
        return ""
    if isinstance(faqs_input, str):
        return clean_multiline_text(faqs_input)
    if isinstance(faqs_input, list):
        lines: list[str] = []
        for idx, item in enumerate(faqs_input, start=1):
            if isinstance(item, dict):
                q = clean_single_line(item.get("question") or item.get("q") or "")
                a = clean_multiline_text(item.get("answer") or item.get("a") or "")
                if q or a:
                    lines.append(f"Q{idx}: {q} / A{idx}: {a}")
            else:
                text = clean_single_line(item)
                if text:
                    lines.append(text)
        return "\n".join(lines)
    return clean_multiline_text(faqs_input)


def format_features(features_input: Any) -> str:
    """Format package features as a readable semicolon-separated list."""
    if not features_input:
        return ""
    if isinstance(features_input, str):
        return clean_multiline_text(features_input)
    if isinstance(features_input, list):
        cleaned = [clean_single_line(f) for f in features_input if clean_single_line(f)]
        return "; ".join(cleaned)
    return clean_single_line(features_input)


def format_tags(tags_input: Any) -> str:
    """Format related tags as comma-separated values."""
    if not tags_input:
        return ""
    if isinstance(tags_input, str):
        parts = [clean_single_line(p) for p in tags_input.split(",") if clean_single_line(p)]
        return ", ".join(parts)
    if isinstance(tags_input, list):
        parts = [clean_single_line(p) for p in tags_input if clean_single_line(p)]
        return ", ".join(parts)
    return clean_single_line(tags_input)


def format_images(images_input: Any) -> str:
    """Format ordered image URLs or relative paths separated by line breaks."""
    if not images_input:
        return ""
    if isinstance(images_input, str):
        lines = [line.strip() for line in images_input.splitlines() if line.strip()]
        return "\n".join(lines)
    if isinstance(images_input, list):
        lines = [str(item).strip() for item in images_input if str(item).strip()]
        return "\n".join(lines)
    return str(images_input).strip()


def normalize_gig_record(raw: dict[str, Any]) -> dict[str, Any]:
    """
    Map a raw parsed/submitted gig dictionary into the canonical 29-field record.
    Missing fields remain blank/None; industry is never inferred.
    """
    record: dict[str, Any] = {col: "" for col in DB_FIELD_NAMES}
    record["gig_url"] = normalize_url(raw.get("gig_url", ""))
    record["gig_title"] = clean_single_line(raw.get("gig_title"))
    record["seller_username"] = clean_single_line(raw.get("seller_username"))
    record["industry"] = clean_single_line(raw.get("industry"))
    record["service_type"] = clean_single_line(raw.get("service_type"))
    record["metadata"] = clean_single_line(raw.get("metadata"))
    record["gig_description"] = clean_multiline_text(raw.get("gig_description"))

    for tier in ("basic", "standard", "premium"):
        price, currency = parse_price_and_currency(
            raw.get(f"{tier}_price"), raw.get(f"{tier}_currency")
        )
        record[f"{tier}_price"] = price
        record[f"{tier}_currency"] = currency
        record[f"{tier}_name"] = clean_single_line(raw.get(f"{tier}_name"))
        record[f"{tier}_description"] = clean_multiline_text(
            raw.get(f"{tier}_description")
        )
        record[f"{tier}_delivery"] = clean_single_line(raw.get(f"{tier}_delivery"))
        record[f"{tier}_features"] = format_features(raw.get(f"{tier}_features"))

    record["faqs"] = format_faqs(raw.get("faqs"))
    record["related_tags"] = format_tags(raw.get("related_tags"))
    record["total_reviews"] = parse_int_or_none(raw.get("total_reviews"))
    record["average_rating"] = parse_float_or_none(raw.get("average_rating"))
    record["gig_images"] = format_images(raw.get("gig_images"))
    record["scraped_date"] = clean_single_line(raw.get("scraped_date")) or utc_now_iso()
    return record


SAMPLE_GIGS: list[dict[str, Any]] = [
    {
        "gig_url": "https://sample.gigscope.local/gigs/flask-web-app-development",
        "gig_title": "Build a clean Flask web application with SQLite and Excel export",
        "seller_username": "dev_studio_north",
        "industry": "Software Development",
        "gig_description": (
            "I will build a maintainable, local-first Python Flask web application tailored to your workflow.\n\n"
            "What you get:\n"
            "- Clean Bootstrap 5 user interface\n"
            "- Parameterized SQLite database schema\n"
            "- Formatted OpenPyXL spreadsheet exports"
        ),
        "basic_price": 75.0,
        "basic_currency": "USD",
        "basic_name": "Starter App",
        "basic_description": "Single-page Flask utility with SQLite storage and CSV/XLSX export.",
        "basic_delivery": "3 days",
        "basic_features": ["Flask backend", "SQLite setup", "Basic UI", "1 revision"],
        "standard_price": 150.0,
        "standard_currency": "USD",
        "standard_name": "Standard CRUD App",
        "standard_description": "Multi-page dashboard with search, filters, pagination, and Excel export.",
        "standard_delivery": "5 days",
        "standard_features": ["Multi-page UI", "Search & filters", "XLSX export", "3 revisions"],
        "premium_price": 280.0,
        "premium_currency": "USD",
        "premium_name": "Full Modular Monolith",
        "premium_description": "Complete application with automated tests, backup tools, and documentation.",
        "premium_delivery": "7 days",
        "premium_features": ["Full test suite", "Backup helper", "Documentation", "5 revisions"],
        "faqs": [
            {
                "question": "Does it run locally without paid APIs?",
                "answer": "Yes, everything runs locally using Python, Flask, and SQLite.",
            },
            {
                "question": "Can I export filtered records to Excel?",
                "answer": "Yes, you can export all, selected, or filtered records to .xlsx.",
            },
        ],
        "related_tags": ["python", "flask", "sqlite", "openpyxl", "web-app"],
        "total_reviews": 42,
        "average_rating": 4.9,
        "gig_images": [
            "https://sample.gigscope.local/assets/flask-dashboard.png",
            "https://sample.gigscope.local/assets/excel-export.png",
        ],
    },
    {
        "gig_url": "https://sample.gigscope.local/gigs/technical-seo-audit-report",
        "gig_title": "Conduct a structured technical SEO audit and actionable spreadsheet",
        "seller_username": "clarity_metrics",
        "industry": "Digital Marketing",
        "gig_description": (
            "Comprehensive crawl diagnostics and prioritized remediation roadmap.\n\n"
            "Included checks:\n"
            "- Indexation and canonical review\n"
            "- Core Web Vitals summary\n"
            "- Structured data validation"
        ),
        "basic_price": 50.0,
        "basic_currency": "USD",
        "basic_name": "Quick Audit",
        "basic_description": "Up to 100 URLs reviewed with top 10 priority fixes.",
        "basic_delivery": "2 days",
        "basic_features": ["Crawl summary", "Top 10 fixes", "PDF + XLSX report"],
        "standard_price": 110.0,
        "standard_currency": "USD",
        "standard_name": "Growth Audit",
        "standard_description": "Up to 1,000 URLs with full metadata and internal linking review.",
        "standard_delivery": "4 days",
        "standard_features": ["1,000 URLs", "Metadata sheet", "Internal link map"],
        "premium_price": 220.0,
        "premium_currency": "USD",
        "premium_name": "Enterprise Audit",
        "premium_description": "Full site audit plus 30-minute walkthrough notes.",
        "premium_delivery": "6 days",
        "premium_features": ["Unlimited URLs", "Schema audit", "Walkthrough notes"],
        "faqs": [
            {
                "question": "What format is the final deliverable?",
                "answer": "You receive a formatted Excel workbook and summary checklist.",
            }
        ],
        "related_tags": ["seo", "technical-audit", "spreadsheet", "marketing"],
        "total_reviews": 19,
        "average_rating": 4.8,
        "gig_images": ["https://sample.gigscope.local/assets/seo-audit.png"],
    },
    {
        "gig_url": "https://sample.gigscope.local/gigs/minimal-brand-identity-kit",
        "gig_title": "Design a clean minimalist brand identity and typography guide",
        "seller_username": "atelier_grid",
        "industry": "",
        "gig_description": (
            "Thoughtful, restrained visual identity built for clarity and longevity."
        ),
        "basic_price": 90.0,
        "basic_currency": "EUR",
        "basic_name": "Essential Mark",
        "basic_description": "Primary logo in SVG and PNG formats.",
        "basic_delivery": "3 days",
        "basic_features": ["1 concept", "SVG & PNG files"],
        "standard_price": None,
        "standard_currency": "",
        "standard_name": "",
        "standard_description": "",
        "standard_delivery": "",
        "standard_features": "",
        "premium_price": None,
        "premium_currency": "",
        "premium_name": "",
        "premium_description": "",
        "premium_delivery": "",
        "premium_features": "",
        "faqs": [],
        "related_tags": ["branding", "logo", "minimalist"],
        "total_reviews": 7,
        "average_rating": 5.0,
        "gig_images": ["https://sample.gigscope.local/assets/brand-kit.png"],
    },
]
