"""OpenPyXL single-worksheet Excel exporter for GigScope."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.drawing.image import Image as OpenpyxlImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from database.db import DB_FIELD_NAMES, GIG_COLUMNS

NUMERIC_FLOAT_COLUMNS = {
    "basic_price",
    "standard_price",
    "premium_price",
    "average_rating",
}
NUMERIC_INT_COLUMNS = {"total_reviews"}

LONG_TEXT_COLUMNS = {
    "gig_description",
    "basic_description",
    "basic_features",
    "standard_description",
    "standard_features",
    "premium_description",
    "premium_features",
    "faqs",
    "gig_images",
}

COLUMN_WIDTHS = {
    "gig_url": 36,
    "gig_title": 34,
    "seller_username": 20,
    "industry": 22,
    "service_type": 22,
    "metadata": 30,
    "gig_description": 45,
    "basic_price": 13,
    "basic_currency": 15,
    "basic_name": 20,
    "basic_description": 32,
    "basic_delivery": 16,
    "basic_features": 32,
    "standard_price": 15,
    "standard_currency": 17,
    "standard_name": 20,
    "standard_description": 32,
    "standard_delivery": 18,
    "standard_features": 32,
    "premium_price": 15,
    "premium_currency": 17,
    "premium_name": 20,
    "premium_description": 32,
    "premium_delivery": 18,
    "premium_features": 32,
    "faqs": 42,
    "related_tags": 28,
    "total_reviews": 14,
    "average_rating": 15,
    "gig_images": 38,
    "scraped_date": 21,
}


def export_gigs_to_excel(
    gigs: list[dict[str, Any]], output_dir: Path | str, filename: str | None = None
) -> Path:
    """
    Export gig records to a formatted single-worksheet .xlsx workbook.
    One gig = one Excel row, with the 29 documented columns.
    """
    dest_dir = Path(output_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    if not filename:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"gigscope_export_{stamp}.xlsx"
    output_path = dest_dir / filename

    wb = Workbook()
    ws = wb.active
    ws.title = "Gigs"

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

    body_font = Font(name="Calibri", size=10, color="1E293B")
    link_font = Font(name="Calibri", size=10, color="0D6EFD", underline="single")
    wrap_alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    num_alignment = Alignment(horizontal="right", vertical="top")

    # Write header row
    for col_idx, (db_col, header_label) in enumerate(GIG_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header_label)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
        ws.column_dimensions[get_column_letter(col_idx)].width = COLUMN_WIDTHS.get(
            db_col, 18
        )
    ws.row_dimensions[1].height = 26

    # Write one row per gig
    images_col_idx = DB_FIELD_NAMES.index("gig_images") + 1

    for row_idx, gig in enumerate(gigs, start=2):
        has_embedded_image = False
        for col_idx, (db_col, _) in enumerate(GIG_COLUMNS, start=1):
            raw_val = gig.get(db_col)

            if db_col in NUMERIC_FLOAT_COLUMNS:
                val = float(raw_val) if raw_val not in (None, "") else None
                cell = ws.cell(row=row_idx, column=col_idx, value=val)
                cell.font = body_font
                cell.alignment = num_alignment
                if val is not None:
                    cell.number_format = "#,##0.00" if db_col != "average_rating" else "0.00"
            elif db_col in NUMERIC_INT_COLUMNS:
                val = int(raw_val) if raw_val not in (None, "") else None
                cell = ws.cell(row=row_idx, column=col_idx, value=val)
                cell.font = body_font
                cell.alignment = num_alignment
                if val is not None:
                    cell.number_format = "#,##0"
            elif db_col == "gig_url":
                url_str = str(raw_val or "").strip()
                cell = ws.cell(row=row_idx, column=col_idx, value=url_str)
                cell.alignment = wrap_alignment
                if url_str.startswith(("http://", "https://")):
                    cell.hyperlink = url_str
                    cell.font = link_font
                else:
                    cell.font = body_font
            elif db_col == "gig_images":
                # Check if there is a local image file to embed
                val_str = "" if raw_val is None else str(raw_val).strip()
                embedded = False
                lines = [ln.strip() for ln in val_str.splitlines() if ln.strip()]
                for ln in lines:
                    p = Path(ln)
                    if p.exists() and p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"):
                        try:
                            img = OpenpyxlImage(str(p))
                            # Scale thumbnail gracefully to fit row
                            orig_w, orig_h = img.width, img.height
                            max_w, max_h = 100, 75
                            scale = min(max_w / orig_w, max_h / orig_h, 1.0)
                            img.width = int(orig_w * scale)
                            img.height = int(orig_h * scale)
                            cell_coord = f"{get_column_letter(col_idx)}{row_idx}"
                            ws.add_image(img, cell_coord)
                            embedded = True
                            has_embedded_image = True
                            break
                        except Exception:
                            pass
                cell = ws.cell(row=row_idx, column=col_idx, value=val_str if not embedded else "")
                cell.font = body_font
                cell.alignment = wrap_alignment
            else:
                cell = ws.cell(
                    row=row_idx,
                    column=col_idx,
                    value="" if raw_val is None else str(raw_val),
                )
                cell.font = body_font
                cell.alignment = wrap_alignment

        if has_embedded_image:
            ws.row_dimensions[row_idx].height = 60

    # Freeze header row and enable AutoFilter
    ws.freeze_panes = "A2"
    last_col_letter = get_column_letter(len(GIG_COLUMNS))
    last_row = max(1, len(gigs) + 1)
    ws.auto_filter.ref = f"A1:{last_col_letter}{last_row}"

    wb.save(str(output_path))
    return output_path
