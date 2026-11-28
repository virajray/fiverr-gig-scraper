"""HTML/JSON-LD/OpenGraph parser for live gig and service web pages."""

from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup

from scraper.processor import normalize_gig_record


def _extract_meta(soup: BeautifulSoup, attr_name: str, attr_val: str) -> str:
    tag = soup.find("meta", attrs={attr_name: attr_val})
    if tag and tag.get("content"):
        return str(tag["content"]).strip()
    return ""


def _extract_description_wrapper(soup: BeautifulSoup) -> str:
    """Extract full text from a .description-wrapper or #description-wrapper element."""
    wrapper = soup.find(class_="description-wrapper") or soup.find(
        id="description-wrapper"
    )
    if wrapper is None:
        return ""

    blocks: list[str] = []
    for child in wrapper.find_all(["p", "li", "h2", "h3", "h4", "div"], recursive=True):
        # Skip container divs that wrap other block elements to avoid duplication.
        if child.name == "div" and child.find(["p", "li", "h2", "h3", "h4", "div"]):
            continue
        text = child.get_text(" ", strip=True)
        if not text:
            continue
        if child.name == "li" and not text.startswith(("-", "*", "•")):
            text = f"- {text}"
        blocks.append(text)

    if blocks:
        return "\n\n".join(blocks)

    for br in wrapper.find_all("br"):
        br.replace_with("\n")
    return wrapper.get_text("\n", strip=True)


def _extract_gig_tags(soup: BeautifulSoup) -> list[str]:
    """Extract related tags from .gig-tags-container or #gig-tags-container."""
    container = soup.find(class_="gig-tags-container") or soup.find(
        id="gig-tags-container"
    )
    if container is None:
        return []

    tags: list[str] = []
    seen: set[str] = set()
    items = container.find_all(["a", "li"])
    for el in items:
        text = el.get_text(" ", strip=True)
        if text and text.lower() not in seen:
            seen.add(text.lower())
            tags.append(text)

    if tags:
        return tags

    raw_text = container.get_text(",", strip=True)
    return [part.strip() for part in raw_text.split(",") if part.strip()]


def _extract_seller_username(soup: BeautifulSoup) -> str:
    """
    Extract seller name from 'Scroll to about the seller' element or link,
    with fallbacks to profile links, schema/meta, etc.
    """
    # 1. Look for element with aria-label / title / text matching 'Scroll to about the seller'
    seller_scroll = soup.find(
        lambda tag: tag.name in ("a", "button", "div", "span")
        and (
            "scroll to about the seller" in (tag.get("aria-label") or "").lower()
            or "scroll to about the seller" in (tag.get("title") or "").lower()
            or "scroll to about the seller" in tag.get_text(" ", strip=True).lower()
        )
    )
    if seller_scroll:
        text = seller_scroll.get_text(" ", strip=True)
        cleaned = re.sub(r"(?i)scroll\s+to\s+about\s+(the\s+)?seller[:\s-]*", "", text).strip()
        if cleaned:
            return cleaned

        parent = seller_scroll.parent
        if parent:
            user_link = parent.find("a", href=re.compile(r"^/[a-zA-Z0-9_-]+/?$"))
            if user_link and user_link.get_text(strip=True):
                return user_link.get_text(" ", strip=True)

    about_seller = soup.find(class_=re.compile(r"seller-profile|about-seller|seller-card", re.I)) or soup.find(
        id=re.compile(r"about-seller", re.I)
    )
    if about_seller:
        name_el = about_seller.find(["h2", "h3", "h4", "a", "strong"], class_=re.compile(r"name|username", re.I))
        if name_el and name_el.get_text(strip=True):
            return name_el.get_text(" ", strip=True)

    return ""


def _extract_metadata_attributes(soup: BeautifulSoup) -> dict[str, str]:
    """
    Extract data from metadata elements like <li class='metadata-attribute'>:
    Extracts Industry, Service Type, and any other metadata fields under their respective subheadings.
    """
    attributes: dict[str, list[str]] = {}

    for attr_li in soup.find_all(["li", "div"], class_=re.compile(r"metadata-attribute|gig-metadata", re.I)):
        label_el = attr_li.find(["p", "span", "strong", "h3", "h4", "label"])
        label_text = label_el.get_text(" ", strip=True) if label_el else ""
        if not label_text:
            continue

        label_key = label_text.strip().rstrip(":")

        ul = attr_li.find(["ul", "ol"])
        if ul:
            values = [
                li.get_text(" ", strip=True)
                for li in ul.find_all("li")
                if li.get_text(strip=True)
            ]
        else:
            text = attr_li.get_text(" ", strip=True)
            val_text = re.sub(f"^{re.escape(label_text)}", "", text, flags=re.I).strip()
            values = [val_text] if val_text else []

        if values:
            if label_key not in attributes:
                attributes[label_key] = []
            for v in values:
                if v and v not in attributes[label_key]:
                    attributes[label_key].append(v)

    result: dict[str, str] = {}
    other_metadata: list[str] = []

    for key, vals in attributes.items():
        joined_val = ", ".join(vals)
        k_lower = key.lower()
        if "industry" in k_lower:
            result["industry"] = joined_val
        elif "service type" in k_lower:
            result["service_type"] = joined_val
        else:
            other_metadata.append(f"{key}: {joined_val}")

    if other_metadata:
        result["metadata"] = "; ".join(other_metadata)

    return result


def _extract_packages_table(soup: BeautifulSoup) -> dict[str, Any]:
    """
    Extract Basic, Standard, and Premium package data from:
    1. .price-wrapper elements (highest priority for prices — one per tier column)
    2. .gig-page-packages-table <table> for all other package fields.
    """
    tiers = ("basic", "standard", "premium")
    result: dict[str, Any] = {}
    features_by_tier: dict[str, list[str]] = {t: [] for t in tiers}

    # --- 1. Extract prices from .price-wrapper elements ---
    # Fiverr renders one .price-wrapper per package column in document order:
    #   <span class="price-wrapper">$50</span>   → Basic
    #   <span class="price-wrapper">$120</span>  → Standard
    #   <span class="price-wrapper">$250</span>  → Premium
    price_els = soup.find_all(class_="price-wrapper")
    for idx, el in enumerate(price_els[:3]):
        tier = tiers[idx]
        price_text = el.get_text(" ", strip=True)
        if price_text:
            result[f"{tier}_price"] = price_text

    # --- 2. Fall back to table for all other fields ---
    container = soup.find(class_="gig-page-packages-table")
    if container is None:
        for tier in tiers:
            if features_by_tier[tier]:
                result[f"{tier}_features"] = features_by_tier[tier]
        return result

    table = container if container.name == "table" else container.find("table")
    if table is None:
        for tier in tiers:
            if features_by_tier[tier]:
                result[f"{tier}_features"] = features_by_tier[tier]
        return result

    rows = table.find_all("tr")
    if not rows:
        return result

    # Determine column offset from header row
    first_cells = rows[0].find_all(["th", "td"], recursive=False)
    if len(first_cells) >= 4:
        col_offset = 1
    elif len(first_cells) == 3:
        col_offset = 0
    else:
        return result

    # Parse header row: package name (and price if not already found via .price-wrapper)
    for idx, tier in enumerate(tiers):
        cell_idx = idx + col_offset
        if cell_idx >= len(first_cells):
            continue
        cell = first_cells[cell_idx]

        # Remove any .price-wrapper sub-elements before reading the header
        # to avoid double-counting price text that was already captured above.
        cell_copy = BeautifulSoup(str(cell), "html.parser")
        for price_el in cell_copy.find_all(class_="price-wrapper"):
            price_el.decompose()

        lines = [
            ln.strip()
            for ln in cell_copy.get_text("\n", strip=True).splitlines()
            if ln.strip()
        ]
        remaining_lines: list[str] = []
        for ln in lines:
            if not result.get(f"{tier}_price") and re.search(
                r"([$€£₹]|USD|EUR|GBP|INR|\d+(?:,\d{{3}})*(?:\.\d+)?)", ln, re.I
            ) and re.search(r"\d", ln):
                result[f"{tier}_price"] = ln
            elif ln.lower() != tier:
                remaining_lines.append(ln)
        if remaining_lines and not result.get(f"{tier}_name"):
            result[f"{tier}_name"] = remaining_lines[0]

    # Parse remaining rows: description, delivery, features
    for row in rows[1:]:
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) < col_offset + 1:
            continue

        row_label = cells[0].get_text(" ", strip=True) if col_offset == 1 else ""
        label_lower = row_label.lower()

        if row.find("button") and not row_label:
            continue

        for idx, tier in enumerate(tiers):
            cell_idx = idx + col_offset
            if cell_idx >= len(cells):
                continue
            cell = cells[cell_idx]
            text = cell.get_text(" ", strip=True)

            if "description" in label_lower or "summary" in label_lower:
                if text:
                    result[f"{tier}_description"] = text
            elif "delivery" in label_lower:
                if text:
                    result[f"{tier}_delivery"] = text
            elif "price" in label_lower:
                if not result.get(f"{tier}_price") and text:
                    result[f"{tier}_price"] = text
            elif label_lower in ("package", "package name", "name", "title"):
                if text:
                    result[f"{tier}_name"] = text
            elif row_label:
                if text in ("", "-", "—", "No", "no", "×", "✗"):
                    continue
                if text in ("✓", "✔", "Yes", "yes") or (
                    not text and (cell.find("svg") or cell.find("i"))
                ):
                    features_by_tier[tier].append(row_label)
                else:
                    features_by_tier[tier].append(f"{row_label}: {text}")

    for tier in tiers:
        if features_by_tier[tier]:
            result[f"{tier}_features"] = features_by_tier[tier]

    return result


def parse_authorized_html(html: str, source_url: str) -> dict[str, Any]:
    """
    Parse an HTML page into a normalized 29-field gig record.

    Supports:
    1. Embedded <script id="gigscope-data" type="application/json">
    2. JSON-LD (<script type="application/ld+json">) including Product, Service,
       Offer, AggregateRating, FAQPage
    3. OpenGraph / standard <meta> tags and semantic HTML fallbacks
    Missing fields remain blank/None; industry is never inferred.
    """
    soup = BeautifulSoup(html, "html.parser")
    raw: dict[str, Any] = {"gig_url": source_url}

    # 1. Explicit GigScope JSON payload if provided
    explicit_script = soup.find(
        "script", attrs={"id": "gigscope-data", "type": "application/json"}
    )
    if explicit_script and explicit_script.string:
        try:
            payload = json.loads(explicit_script.string)
            if isinstance(payload, dict):
                raw.update(payload)
                raw["gig_url"] = source_url
                return normalize_gig_record(raw)
        except json.JSONDecodeError:
            pass

    # 2. JSON-LD blocks (Product / Service / FAQPage)
    faq_pairs: list[dict[str, str]] = []
    images: list[str] = []

    for ld_script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        if not ld_script.string:
            continue
        try:
            ld_data = json.loads(ld_script.string)
        except json.JSONDecodeError:
            continue

        nodes = ld_data if isinstance(ld_data, list) else [ld_data]
        # Unwrap @graph if present
        expanded: list[dict[str, Any]] = []
        for node in nodes:
            if isinstance(node, dict) and isinstance(node.get("@graph"), list):
                expanded.extend(n for n in node["@graph"] if isinstance(n, dict))
            elif isinstance(node, dict):
                expanded.append(node)

        for ld in expanded:
            ld_type = str(ld.get("@type", "")).lower()
            if ld_type == "faqpage" and isinstance(ld.get("mainEntity"), list):
                for q_item in ld["mainEntity"]:
                    if not isinstance(q_item, dict):
                        continue
                    q_text = q_item.get("name", "")
                    ans = q_item.get("acceptedAnswer")
                    a_text = ans.get("text", "") if isinstance(ans, dict) else ""
                    if q_text or a_text:
                        faq_pairs.append({"question": q_text, "answer": a_text})
                continue

            if not raw.get("gig_title") and ld.get("name"):
                raw["gig_title"] = ld.get("name")
            if not raw.get("gig_description") and ld.get("description"):
                raw["gig_description"] = ld.get("description")
            if not raw.get("industry") and ld.get("category"):
                raw["industry"] = ld.get("category")
            if not raw.get("related_tags") and ld.get("keywords"):
                raw["related_tags"] = ld.get("keywords")

            author = ld.get("author") or ld.get("provider") or ld.get("brand")
            if not raw.get("seller_username") and isinstance(author, dict):
                raw["seller_username"] = author.get("name") or author.get("alternateName", "")

            agg = ld.get("aggregateRating")
            if isinstance(agg, dict):
                if raw.get("average_rating") is None:
                    raw["average_rating"] = agg.get("ratingValue")
                if raw.get("total_reviews") is None:
                    raw["total_reviews"] = agg.get("reviewCount") or agg.get("ratingCount")

            offers = ld.get("offers")
            if isinstance(offers, dict):
                offers = [offers]
            if isinstance(offers, list):
                tiers = ("basic", "standard", "premium")
                for idx, offer in enumerate(offers[:3]):
                    if not isinstance(offer, dict):
                        continue
                    tier = tiers[idx]
                    if raw.get(f"{tier}_price") is None:
                        raw[f"{tier}_price"] = offer.get("price") or offer.get("lowPrice")
                    if not raw.get(f"{tier}_currency"):
                        raw[f"{tier}_currency"] = offer.get("priceCurrency", "")
                    if not raw.get(f"{tier}_name") and offer.get("name"):
                        raw[f"{tier}_name"] = offer.get("name")
                    if not raw.get(f"{tier}_description") and offer.get("description"):
                        raw[f"{tier}_description"] = offer.get("description")

            ld_img = ld.get("image")
            if isinstance(ld_img, str) and ld_img not in images:
                images.append(ld_img)
            elif isinstance(ld_img, list):
                for item in ld_img:
                    if isinstance(item, str) and item not in images:
                        images.append(item)
                    elif isinstance(item, dict) and item.get("url") and item["url"] not in images:
                        images.append(item["url"])

    if faq_pairs and not raw.get("faqs"):
        raw["faqs"] = faq_pairs

    # 3. OpenGraph / Meta / Semantic HTML fallbacks
    wrapper_desc = _extract_description_wrapper(soup)
    if wrapper_desc:
        raw["gig_description"] = wrapper_desc

    gig_tags = _extract_gig_tags(soup)
    if gig_tags:
        raw["related_tags"] = gig_tags

    # Extract metadata attributes (Industry, Service Type, Metadata)
    metadata_attrs = _extract_metadata_attributes(soup)
    for k, v in metadata_attrs.items():
        if v:
            raw[k] = v

    pkg_data = _extract_packages_table(soup)
    for key, val in pkg_data.items():
        if val not in (None, "", []):
            raw[key] = val

    # Extract seller name (highest priority from 'Scroll to about the seller' or seller card)
    seller_name = _extract_seller_username(soup)
    if seller_name:
        raw["seller_username"] = seller_name

    if not raw.get("gig_title"):
        raw["gig_title"] = (
            _extract_meta(soup, "property", "og:title")
            or _extract_meta(soup, "name", "twitter:title")
            or (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else "")
            or (soup.title.get_text(" ", strip=True) if soup.title else "")
        )

    if not raw.get("gig_description"):
        raw["gig_description"] = (
            _extract_meta(soup, "property", "og:description")
            or _extract_meta(soup, "name", "description")
            or _extract_meta(soup, "name", "twitter:description")
        )

    if not raw.get("gig_description"):
        main_el = soup.find("main") or soup.find("article") or soup.body
        if main_el:
            paragraphs = [
                p.get_text(" ", strip=True)
                for p in main_el.find_all("p")
                if p.get_text(strip=True)
            ]
            if paragraphs:
                raw["gig_description"] = "\n\n".join(paragraphs[:10])

    if not raw.get("seller_username"):
        raw["seller_username"] = (
            _extract_meta(soup, "name", "author")
            or _extract_meta(soup, "property", "og:site_name")
        )

    if not raw.get("related_tags"):
        raw["related_tags"] = _extract_meta(soup, "name", "keywords")

    og_image = _extract_meta(soup, "property", "og:image")
    if og_image and og_image not in images:
        images.append(og_image)
    if images and not raw.get("gig_images"):
        raw["gig_images"] = images

    return normalize_gig_record(raw)
