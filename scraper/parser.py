"""HTML/JSON-LD/OpenGraph parser for live gig and service web pages."""

from __future__ import annotations

import json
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
