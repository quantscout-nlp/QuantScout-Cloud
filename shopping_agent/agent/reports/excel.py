"""Sortable, filterable Excel workbook, and reading your Y/N approvals back for `upload`."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from ..models import Deal

H_APPROVED, H_QTY, H_ID = "approved", "qty", "deal_id"
MONEY, PCT = '"$"#,##0.00', "0%"

# (header, width, number format, getter)
COLUMNS = [
    (H_APPROVED, 10, None, lambda d, cfg: "N"),
    (H_QTY, 6, None, lambda d, cfg: 1),
    ("status", 12, None, lambda d, cfg: d.status),
    ("category", 18, None, lambda d, cfg: cfg.label_of(d.category)),
    ("title", 52, None, lambda d, cfg: d.title),
    ("brand", 14, None, lambda d, cfg: d.brand),
    ("retailer", 14, None, lambda d, cfg: d.retailer),
    ("online/in-store", 11, None, lambda d, cfg: d.channel),
    ("location", 20, None, lambda d, cfg: d.location),
    ("buy price", 10, MONEY, lambda d, cfg: d.price),
    ("list price", 10, MONEY, lambda d, cfg: d.list_price),
    ("% off", 8, "0.0", lambda d, cfg: d.percent_off),
    ("resale ref", 10, MONEY, lambda d, cfg: d.resale_price),
    ("sell price", 10, MONEY, lambda d, cfg: d.sell_price),
    ("profit", 10, MONEY, lambda d, cfg: d.profit),
    ("roi", 8, PCT, lambda d, cfg: d.roi),
    ("demand", 8, "0", lambda d, cfg: d.demand),
    ("ebay price", 10, MONEY, lambda d, cfg: d.ebay_price),
    ("ebay kind", 8, None, lambda d, cfg: d.ebay_kind),
    ("amazon price", 10, MONEY, lambda d, cfg: d.amazon_price),
    ("sales rank", 10, "#,##0", lambda d, cfg: d.sales_rank),
    ("in stock", 8, None, lambda d, cfg: "yes" if d.in_stock else "NO"),
    ("flags", 28, None, lambda d, cfg: ", ".join(d.flags)),
    ("rejection reasons", 34, None, lambda d, cfg: "; ".join(d.reasons)),
    ("previous price", 10, MONEY, lambda d, cfg: d.prev_price),
    ("link", 8, None, lambda d, cfg: d.url),
    ("image", 8, None, lambda d, cfg: d.image_url),
    ("upc", 14, None, lambda d, cfg: d.upc),
    (H_ID, 14, None, lambda d, cfg: d.deal_id),
    ("checked", 18, None, lambda d, cfg: d.checked_at),
]
HEADERS = [c[0] for c in COLUMNS]


def _sheet_title(name: str, used: set[str]) -> str:
    base = re.sub(r"[\\/*?:\[\]]", "", name)[:28] or "Other"
    title, n = base, 2
    while title in used:
        title, n = f"{base}{n}", n + 1
    used.add(title)
    return title


def _fill_sheet(ws, deals: list[Deal], cfg) -> None:
    ws.append(HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3864")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 30
    link_cols = {HEADERS.index("link") + 1, HEADERS.index("image") + 1}
    for d in deals:
        ws.append([c[3](d, cfg) for c in COLUMNS])
        row = ws.max_row
        for col in link_cols:
            cell = ws.cell(row=row, column=col)
            if cell.value:
                cell.hyperlink, cell.value = cell.value, "open"
                cell.font = Font(color="0563C1", underline="single")
    for i, (header, width, fmt, _) in enumerate(COLUMNS, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
        if fmt:
            for row in range(2, ws.max_row + 1):
                ws.cell(row=row, column=i).number_format = fmt
    last = max(ws.max_row, 2)
    ws.freeze_panes = "F2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{last}"
    dv = DataValidation(type="list", formula1='"Y,N"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"A2:A{last}")
    roi_col = get_column_letter(HEADERS.index("roi") + 1)
    ws.conditional_formatting.add(f"{roi_col}2:{roi_col}{last}", CellIsRule(
        operator="greaterThanOrEqual", formula=["0.5"], fill=PatternFill("solid", bgColor="C6EFCE")))
    ws.conditional_formatting.add(f"A2:{get_column_letter(len(COLUMNS))}{last}", FormulaRule(
        formula=['$C2="REJECTED"'], font=Font(color="9C0006"), fill=PatternFill("solid", bgColor="FFC7CE")))
    ws.conditional_formatting.add(f"A2:{get_column_letter(len(COLUMNS))}{last}", FormulaRule(
        formula=['$C2="REVIEW"'], fill=PatternFill("solid", bgColor="FFEB9C")))


def write_excel(deals: list[Deal], cfg, path: Path, result=None) -> Path:
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    counts = {s: sum(1 for d in deals if d.status == s) for s in ("APPROVABLE", "REVIEW", "REJECTED")}
    rows = [
        ("Shopping Agent report", date.today().isoformat()),
        ("", ""),
        ("Approvable (passed all rules)", counts["APPROVABLE"]),
        ("Review (not enough market data)", counts["REVIEW"]),
        ("Rejected", counts["REJECTED"]),
        ("Hidden (seen before, price unchanged)", getattr(result, "hidden_seen", 0)),
        ("Sources skipped (no key)", ", ".join(getattr(result, "skipped_sources", [])) or "none"),
        ("", ""),
        ("Rules used", ""),
        ("Minimum ROI", cfg.get("scoring", "min_roi")), ("Minimum profit ($)", cfg.get("scoring", "min_profit")),
        ("Shopify fee", f"{cfg.get('scoring', 'shopify_fee_pct')} + ${cfg.get('scoring', 'shopify_fee_fixed')}"),
        ("Buy-side sales tax", cfg.get("scoring", "buy_tax_rate")),
        ("Resale basis", cfg.get("scoring", "resale_basis")),
        ("", ""),
        ("How to use", ""),
        ("1.", "Filter/sort any sheet with the header arrows. Same deals appear on 'All Deals' and on each category sheet."),
        ("2.", "In column A set approved = Y for deals you will buy. Set qty (units per size/variant) in column B."),
        ("3.", "Save the file, then run:  python main.py upload   (creates DRAFT products only)."),
        ("4.", "REJECTED rows are blocked from upload. REVIEW rows have no resale data: check prices yourself first."),
        ("5.", "Flags: BRAND_CAUTION / VERIFY_SOURCING = confirm you may resell; LEAD_ONLY = headline only, verify it; "
               "MARKET_APPROX = resale matched by title not barcode."),
    ]
    for r in rows:
        summary.append(list(r))
    summary.column_dimensions["A"].width = 42
    summary.column_dimensions["B"].width = 110
    summary["A1"].font = Font(bold=True, size=14)
    for r in (9, 16):
        summary.cell(row=r, column=1).font = Font(bold=True)

    used = {"Summary"}
    _fill_sheet(wb.create_sheet(_sheet_title("All Deals", used)), deals, cfg)
    for key, cat in cfg.categories.items():
        subset = [d for d in deals if d.category == key]
        if subset:
            _fill_sheet(wb.create_sheet(_sheet_title(cat.get("label", key), used)), subset, cfg)
    other = [d for d in deals if d.category not in cfg.categories]
    if other:
        _fill_sheet(wb.create_sheet(_sheet_title("Other", used)), other, cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def read_approvals(path: Path) -> dict[str, int]:
    """deal_id -> quantity, for every row you marked approved = Y on any sheet."""
    wb = load_workbook(path, data_only=True)
    approved: dict[str, int] = {}
    for ws in wb.worksheets:
        header = [c.value for c in ws[1]] if ws.max_row else []
        if H_ID not in header or H_APPROVED not in header:
            continue
        i_id, i_ok = header.index(H_ID), header.index(H_APPROVED)
        i_qty = header.index(H_QTY) if H_QTY in header else None
        for row in ws.iter_rows(min_row=2, values_only=True):
            if row[i_id] and str(row[i_ok] or "").strip().lower() in ("y", "yes", "1", "true"):
                try:
                    qty = int(row[i_qty]) if i_qty is not None and row[i_qty] else 1
                except (TypeError, ValueError):
                    qty = 1
                approved[str(row[i_id])] = max(qty, 1)
    return approved
