"""Comprehensive test suite for GigScope V1 (Section 9 & 11)."""

from __future__ import annotations

import re
from pathlib import Path

import openpyxl
import pytest
import requests

from app import create_app
from database.db import (
    GIG_COLUMNS,
    get_gig_by_url,
    insert_gig,
    query_gigs,
    update_settings,
)
from export.excel_export import export_gigs_to_excel
from scraper.collector import AuthorizedHttpSourceAdapter, CollectionError
from scraper.processor import normalize_gig_record, normalize_url, validate_url_against_allowlist


@pytest.fixture()
def app_ctx(tmp_path: Path):
    """Create an isolated GigScope app instance for each test."""
    db_path = tmp_path / "instance" / "test_gigscope.db"
    export_dir = tmp_path / "output"
    backup_dir = tmp_path / "backups"
    image_dir = tmp_path / "images"

    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_path,
            "EXPORT_DIR": export_dir,
            "BACKUP_DIR": backup_dir,
            "IMAGE_DOWNLOAD_DIR": image_dir,
            "SECRET_KEY": "test-secret-key",
        }
    )
    yield app, tmp_path


@pytest.fixture()
def client(app_ctx):
    app, _ = app_ctx
    return app.test_client()


def _get_csrf(client, url: str = "/") -> str:
    resp = client.get(url)
    assert resp.status_code == 200
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
    if match:
        return match.group(1)
    # Fallback: fetch from /collection which always renders a form with csrf_token
    resp = client.get("/collection")
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
    assert match is not None
    return match.group(1)


def test_csrf_protection_enforced(client):
    resp = client.post("/gigs/seed-sample", data={})
    assert resp.status_code == 403


def test_submit_one_valid_url_and_restart_persistence(tmp_path: Path):
    db_path = tmp_path / "instance" / "persist.db"
    export_dir = tmp_path / "output"
    backup_dir = tmp_path / "backups"

    app1 = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_path,
            "EXPORT_DIR": export_dir,
            "BACKUP_DIR": backup_dir,
            "SECRET_KEY": "k1",
        }
    )
    c1 = app1.test_client()
    token = _get_csrf(c1, "/collection")
    resp = c1.post(
        "/collection",
        data={
            "csrf_token": token,
            "urls": "https://sample.gigscope.local/gigs/flask-web-app-development",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    app1.extensions["collection_manager"].wait_for_completion()

    status = app1.extensions["collection_manager"].get_status()
    assert status["successful"] == 1
    assert status["failed"] == 0

    # Simulate app restart with a fresh create_app pointing to the same SQLite file
    app2 = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_path,
            "EXPORT_DIR": export_dir,
            "BACKUP_DIR": backup_dir,
            "SECRET_KEY": "k2",
        }
    )
    records = query_gigs(db_path)["items"]
    assert len(records) == 1
    assert "Flask" in records[0]["gig_title"]
    c2 = app2.test_client()
    dash_html = c2.get("/").get_data(as_text=True)
    assert "1" in dash_html


def test_submit_multiple_and_duplicate_urls(app_ctx, client):
    app, _ = app_ctx
    token = _get_csrf(client, "/collection")
    urls = "\n".join(
        [
            "https://sample.gigscope.local/gigs/flask-web-app-development",
            "https://sample.gigscope.local/gigs/flask-web-app-development/?utm_source=test",
            "https://sample.gigscope.local/gigs/technical-seo-audit-report",
        ]
    )
    client.post("/collection", data={"csrf_token": token, "urls": urls})
    manager = app.extensions["collection_manager"]
    manager.wait_for_completion()
    status = manager.get_status()
    assert status["total"] == 3
    assert status["successful"] == 2
    assert status["duplicates"] == 1
    assert query_gigs(app.config["DATABASE_PATH"])["total"] == 2


def test_missing_fields_and_long_text_preserved(app_ctx, client):
    app, _ = app_ctx
    token = _get_csrf(client, "/collection")
    client.post(
        "/collection",
        data={
            "csrf_token": token,
            "urls": "https://sample.gigscope.local/gigs/minimal-brand-identity-kit",
        },
    )
    app.extensions["collection_manager"].wait_for_completion()
    rec = get_gig_by_url(
        app.config["DATABASE_PATH"],
        "https://sample.gigscope.local/gigs/minimal-brand-identity-kit",
    )
    assert rec is not None
    # Industry is not inferred when blank
    assert rec["industry"] == ""
    assert rec["standard_price"] is None
    assert rec["premium_name"] == ""

    # Long description and multiple FAQs preserved without truncation
    long_desc = ("Paragraph line.\n\n- Bullet item\n" * 80).strip()
    long_faqs = "\n".join([f"Q{i}: Question {i}? / A{i}: Answer {i}." for i in range(1, 15)])
    gig_id = insert_gig(
        app.config["DATABASE_PATH"],
        normalize_gig_record(
            {
                "gig_url": "https://sample.gigscope.local/gigs/long-text-test",
                "gig_title": "Long Text Gig",
                "gig_description": long_desc,
                "faqs": long_faqs,
            }
        ),
    )
    loaded = query_gigs(app.config["DATABASE_PATH"], selected_ids=[gig_id])["items"][0]
    assert len(loaded["gig_description"]) == len(long_desc)
    assert "Q14: Question 14?" in loaded["faqs"]


def test_disallowed_hosts_and_ssrf_rejected_before_outbound_request(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("Outbound HTTP request must not be made for disallowed hosts")

    monkeypatch.setattr(requests, "get", fail_if_called)

    allowlist = ["sample.gigscope.local", "authorized.example.org"]

    ok, _, err = validate_url_against_allowlist("https://www.fiverr.com/user/gig", allowlist)
    assert not ok
    assert "allowlist" in err

    ok, _, err = validate_url_against_allowlist("http://127.0.0.1:8080/admin", allowlist + ["127.0.0.1"])
    assert not ok
    assert "restricted/private IP" in err

    ok, _, err = validate_url_against_allowlist("ftp://authorized.example.org/file", allowlist)
    assert not ok
    assert "http://" in err

    # NAT64 public IPv4 (104.18.114.47) should be allowed; NAT64 loopback (127.0.0.1) blocked
    from scraper.processor import is_ip_disallowed

    assert not is_ip_disallowed("64:ff9b::6812:722f")
    assert is_ip_disallowed("64:ff9b::7f00:1")


def test_source_timeout_reported_without_crashing(app_ctx, client, monkeypatch):
    app, _ = app_ctx
    update_settings(
        app.config["DATABASE_PATH"],
        {"allowed_hosts": ["sample.gigscope.local", "authorized.example.org"]},
    )

    def mock_validate(raw_url, allowed_hosts, resolve_dns=True, allow_public_urls=False):
        return True, normalize_url(raw_url), ""

    def mock_get(*args, **kwargs):
        raise requests.Timeout("Simulated read timeout")

    monkeypatch.setattr("scraper.collector.validate_url_against_allowlist", mock_validate)
    monkeypatch.setattr("scraper.collector.requests.get", mock_get)

    token = _get_csrf(client, "/collection")
    client.post(
        "/collection",
        data={
            "csrf_token": token,
            "urls": "https://authorized.example.org/gigs/123",
        },
    )
    app.extensions["collection_manager"].wait_for_completion()
    status = app.extensions["collection_manager"].get_status()
    assert status["failed"] == 1
    assert "timeout" in status["items"][0]["message"].lower()
    # App remains usable
    assert client.get("/").status_code == 200


def test_edit_delete_and_bulk_delete_with_backup(app_ctx, client):
    app, _ = app_ctx
    token = _get_csrf(client, "/gigs")
    client.post("/gigs/seed-sample", data={"csrf_token": token})
    gigs = query_gigs(app.config["DATABASE_PATH"])["items"]
    assert len(gigs) == 3

    target = gigs[0]
    resp = client.post(
        f"/gigs/{target['id']}/edit",
        data={
            "csrf_token": token,
            "gig_url": target["gig_url"],
            "gig_title": "Edited Gig Title",
            "seller_username": target["seller_username"],
            "industry": "Edited Industry",
            "gig_description": target["gig_description"],
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Edited Gig Title" in resp.get_data(as_text=True)

    # Single delete
    resp = client.post(
        f"/gigs/{target['id']}/delete",
        data={"csrf_token": token},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert query_gigs(app.config["DATABASE_PATH"])["total"] == 2

    # Bulk delete creates backup first
    remaining_ids = [str(g["id"]) for g in query_gigs(app.config["DATABASE_PATH"])["items"]]
    resp = client.post(
        "/gigs/bulk-delete",
        data={"csrf_token": token, "selected_ids": remaining_ids},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert query_gigs(app.config["DATABASE_PATH"])["total"] == 0
    backups = list(app.config["BACKUP_DIR"].glob("gigscope_backup_*.db"))
    assert len(backups) >= 1


def test_excel_export_all_filtered_and_selected(app_ctx, client):
    app, tmp_path = app_ctx
    token = _get_csrf(client, "/gigs")
    client.post("/gigs/seed-sample", data={"csrf_token": token})

    all_gigs = query_gigs(app.config["DATABASE_PATH"])["items"]
    assert len(all_gigs) == 3

    xlsx_path = export_gigs_to_excel(all_gigs, tmp_path / "output", "all.xlsx")
    wb = openpyxl.load_workbook(xlsx_path)
    assert wb.sheetnames == ["Gigs"]
    ws = wb["Gigs"]
    assert ws.max_column == len(GIG_COLUMNS)
    assert ws.max_row == 4  # 1 header + 3 data rows
    assert ws.freeze_panes == "A2"
    headers = [ws.cell(row=1, column=i).value for i in range(1, len(GIG_COLUMNS) + 1)]
    assert headers == [label for _, label in GIG_COLUMNS]
    assert "Gig Image" in headers
    assert "Service_Type" in headers
    assert "Metadata" in headers
    # Numeric price check (Basic_Price column)
    basic_price_col = [col for col, _ in GIG_COLUMNS].index("basic_price") + 1
    assert isinstance(ws.cell(row=2, column=basic_price_col).value, (int, float))

    # Filtered download via route
    resp = client.post(
        "/export/download",
        data={
            "csrf_token": token,
            "scope": "filtered",
            "industry": "Digital Marketing",
        },
    )
    assert resp.status_code == 200
    filtered_file = tmp_path / "filtered.xlsx"
    filtered_file.write_bytes(resp.data)
    wb_filtered = openpyxl.load_workbook(filtered_file)
    assert wb_filtered["Gigs"].max_row == 2  # 1 header + 1 matching row

    # Selected download via route
    selected_id = str(all_gigs[0]["id"])
    resp_sel = client.post(
        "/export/download",
        data={
            "csrf_token": token,
            "scope": "selected",
            "selected_ids_csv": selected_id,
        },
    )
    assert resp_sel.status_code == 200
    sel_file = tmp_path / "selected.xlsx"
    sel_file.write_bytes(resp_sel.data)
    wb_sel = openpyxl.load_workbook(sel_file)
    assert wb_sel["Gigs"].max_row == 2


def test_live_public_url_html_jsonld_parsing(app_ctx, client, monkeypatch):
    app, _ = app_ctx

    sample_html = """
    <html>
      <head>
        <title>Fallback Title</title>
        <meta property="og:image" content="https://cdn.example.org/thumb.png" />
        <script type="application/ld+json">
        {
          "@type": "Service",
          "name": "Social Media Management Service",
          "description": "Full monthly content calendar and engagement.",
          "category": "Digital Marketing",
          "keywords": "social media, content, marketing",
          "author": {"@type": "Person", "name": "alex_marketer"},
          "aggregateRating": {"ratingValue": "4.9", "reviewCount": "31"},
          "offers": [
            {"name": "Basic", "price": "45", "priceCurrency": "USD", "description": "7 days"},
            {"name": "Standard", "price": "95", "priceCurrency": "USD", "description": "14 days"}
          ]
        }
        </script>
      </head>
      <body><h1>Ignored H1</h1></body>
    </html>
    """

    class FakeResp:
        is_redirect = False
        status_code = 200
        encoding = "utf-8"
        headers = {}

        def iter_content(self, chunk_size=16384):
            yield sample_html.encode("utf-8")

        def close(self):
            pass

    monkeypatch.setattr(
        "scraper.collector.validate_url_against_allowlist",
        lambda raw_url, allowed_hosts, resolve_dns=True, allow_public_urls=False: (
            True,
            normalize_url(raw_url),
            "",
        ),
    )
    monkeypatch.setattr("scraper.collector.requests.get", lambda *a, **kw: FakeResp())

    token = _get_csrf(client, "/collection")
    client.post(
        "/collection",
        data={
            "csrf_token": token,
            "urls": "https://public.example.org/services/social-media",
        },
    )
    app.extensions["collection_manager"].wait_for_completion()
    rec = get_gig_by_url(
        app.config["DATABASE_PATH"],
        "https://public.example.org/services/social-media",
    )
    assert rec is not None
    assert rec["gig_title"] == "Social Media Management Service"
    assert rec["seller_username"] == "alex_marketer"
    assert rec["basic_price"] == 45.0
    assert rec["basic_currency"] == "USD"
    assert rec["standard_price"] == 95.0
    assert rec["total_reviews"] == 31
    assert rec["average_rating"] == 4.9
    assert rec["gig_images"].endswith(".png")


def test_description_wrapper_extraction_preserves_paragraphs_and_bullets():
    from scraper.parser import parse_authorized_html

    html = """
    <html>
      <head>
        <title>Sample Service</title>
        <meta name="description" content="Short truncated meta summary" />
      </head>
      <body>
        <h1>Social Media Management</h1>
        <div class="description-wrapper">
          <p>First paragraph with full details.</p>
          <ul>
            <li>Daily posting</li>
            <li>Hashtag research</li>
          </ul>
          <p>Second paragraph closing note.</p>
        </div>
      </body>
    </html>
    """
    rec = parse_authorized_html(html, "https://public.example.org/gig")
    assert "First paragraph with full details." in rec["gig_description"]
    assert "- Daily posting" in rec["gig_description"]
    assert "- Hashtag research" in rec["gig_description"]
    assert "Second paragraph closing note." in rec["gig_description"]
    assert "Short truncated meta summary" not in rec["gig_description"]


def test_gig_tags_container_and_metadata_industry_extraction():
    from scraper.parser import parse_authorized_html

    html = """
    <html>
      <body>
        <a href="#about-seller" aria-label="Scroll to about the seller: super_expert">Scroll to about the seller: super_expert</a>
        <h1>Social Media Management</h1>
        <ul class="metadata">
          <li class="metadata-attribute">
            <p>Platform type</p>
            <ul><li>Instagram</li><li>Facebook</li></ul>
          </li>
          <li class="metadata-attribute">
            <p>Service Type</p>
            <ul><li>Social Media Management</li></ul>
          </li>
          <li class="metadata-attribute">
            <p>Industry</p>
            <ul>
              <li>Animals &amp; pets</li>
              <li>Beauty &amp; cosmetics</li>
              <li>E-commerce</li>
            </ul>
          </li>
        </ul>
        <div class="gig-tags-container">
          <ul>
            <li><a href="/tags/social-media">social media</a></li>
            <li><a href="/tags/content-creator">content creator</a></li>
            <li><a href="/tags/marketing">marketing</a></li>
          </ul>
        </div>
      </body>
    </html>
    """
    rec = parse_authorized_html(html, "https://public.example.org/gig")
    assert rec["seller_username"] == "super_expert"
    assert rec["industry"] == "Animals & pets, Beauty & cosmetics, E-commerce"
    assert rec["service_type"] == "Social Media Management"
    assert "Platform type: Instagram, Facebook" in rec["metadata"]
    assert rec["related_tags"] == "social media, content creator, marketing"


def test_gig_page_packages_table_extraction():
    from scraper.parser import parse_authorized_html

    html = """
    <html>
      <body>
        <h1>Web Design Service</h1>
        <div class="gig-page-packages-table">
          <table>
            <thead>
              <tr>
                <th>Package</th>
                <th>
                  <span class="price-wrapper">$50</span>
                  Starter Site
                </th>
                <th>
                  <span class="price-wrapper">$120</span>
                  Business Site
                </th>
                <th>
                  <span class="price-wrapper">$250</span>
                  Full Store
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Description</td>
                <td>1-page landing site</td>
                <td>5-page responsive site</td>
                <td>Full e-commerce build</td>
              </tr>
              <tr>
                <td>Delivery Time</td>
                <td>3 days</td>
                <td>5 days</td>
                <td>10 days</td>
              </tr>
              <tr>
                <td>Revisions</td>
                <td>2</td>
                <td>5</td>
                <td>Unlimited</td>
              </tr>
              <tr>
                <td>Source code</td>
                <td>—</td>
                <td>✓</td>
                <td>✓</td>
              </tr>
            </tbody>
          </table>
        </div>
      </body>
    </html>
    """
    rec = parse_authorized_html(html, "https://public.example.org/gig-pkg")
    # Prices from .package-type-price
    assert rec["basic_price"] == 50.0
    assert rec["basic_currency"] == "USD"
    assert rec["basic_name"] == "Starter Site"
    assert rec["basic_description"] == "1-page landing site"
    assert rec["basic_delivery"] == "3 days"
    assert rec["basic_features"] == "Revisions: 2"

    assert rec["standard_price"] == 120.0
    assert rec["standard_name"] == "Business Site"
    assert rec["standard_delivery"] == "5 days"
    assert rec["standard_features"] == "Revisions: 5; Source code"

    assert rec["premium_price"] == 250.0
    assert rec["premium_name"] == "Full Store"
    assert rec["premium_delivery"] == "10 days"
    assert rec["premium_features"] == "Revisions: Unlimited; Source code"


def test_package_type_price_standalone_without_table():
    """Prices extracted from .price-wrapper even without a packages table."""
    from scraper.parser import parse_authorized_html

    html = """
    <html>
      <body>
        <h1>Logo Design</h1>
        <span class="price-wrapper">€30</span>
        <span class="price-wrapper">€75</span>
        <span class="price-wrapper">€150</span>
      </body>
    </html>
    """
    rec = parse_authorized_html(html, "https://public.example.org/logo-gig")
    assert rec["basic_price"] == 30.0
    assert rec["basic_currency"] == "EUR"
    assert rec["standard_price"] == 75.0
    assert rec["premium_price"] == 150.0


def test_image_download_and_excel_embedding(tmp_path: Path):
    from PIL import Image as PILImage
    from scraper.collector import download_gig_images

    # Create dummy local images
    img_dir = tmp_path / "downloaded_images"
    img_dir.mkdir(parents=True, exist_ok=True)
    test_img = img_dir / "sample_pic.png"
    pil_img = PILImage.new("RGB", (60, 40), color="blue")
    pil_img.save(test_img)

    # Test excel export embedding
    record = {
        "gig_url": "https://sample.gigscope.local/gigs/image-test",
        "gig_title": "Gig with Embedded Image",
        "gig_images": str(test_img),
    }

    xlsx_path = export_gigs_to_excel([record], tmp_path / "output", "test_images.xlsx")
    wb = openpyxl.load_workbook(xlsx_path)
    ws = wb["Gigs"]
    # Check that openpyxl drawing image was added
    assert len(ws._images) == 1
    assert ws.row_dimensions[2].height == 60
