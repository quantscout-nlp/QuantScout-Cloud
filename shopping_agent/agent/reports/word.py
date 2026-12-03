"""Readable Word summary of the best deals, with thumbnails when the image URLs can be fetched."""
from __future__ import annotations

import io
import logging
from datetime import date
from pathlib import Path

import requests
from docx import Document
from docx.shared import Inches, Pt

from ..models import Deal

log = logging.getLogger("agent.reports")


def fetch_thumbnail(url: str, cache_dir: Path, deal_id: str) -> Path | None:
    if not url:
        return None
    target = cache_dir / f"{deal_id}.jpg"
    if target.exists():
        return target
    try:
        r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200 or len(r.content) > 3_000_000:
            return None
        from PIL import Image
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        img.thumbnail((260, 260))
        cache_dir.mkdir(parents=True, exist_ok=True)
        img.save(target, "JPEG", quality=80)
        return target
    except Exception as exc:
        log.debug("thumbnail failed for %s: %s", url, exc)
        return None


def _money(v) -> str:
    return "n/a" if v is None else f"${v:,.2f}"


def write_word(deals: list[Deal], cfg, path: Path, result=None) -> Path:
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10)
    doc.add_heading(f"Top Deals - {date.today():%B %d, %Y}", 0)
    counts = {s: sum(1 for d in deals if d.status == s) for s in ("APPROVABLE", "REVIEW", "REJECTED")}
    doc.add_paragraph(
        f"{counts['APPROVABLE']} approvable, {counts['REVIEW']} need review, {counts['REJECTED']} rejected. "
        f"Rules: ROI at least {cfg.get('scoring', 'min_roi', default=0):.0%}, profit at least "
        f"${cfg.get('scoring', 'min_profit', default=0):g} after Shopify fees, shipping and tax. "
        "Mark approvals in the Excel file, then run the upload command.")

    top = [d for d in deals if d.status == "APPROVABLE"][: cfg.get("reports", "top_n_word", default=25)]
    doc.add_heading("Best opportunities (by profit)", 1)
    embed = cfg.get("reports", "embed_images", default=True)
    cache = path.parent.parent / "cache" / "images"
    if not top:
        doc.add_paragraph("No deals passed every rule today.")
    else:
        table = doc.add_table(rows=1, cols=5)
        table.style = "Light Grid Accent 1"
        for cell, text in zip(table.rows[0].cells, ["", "Deal", "Buy > Sell", "Profit / ROI", "Where"]):
            cell.text = text
        for d in top:
            cells = table.add_row().cells
            thumb = fetch_thumbnail(d.image_url, cache, d.deal_id) if embed else None
            if thumb:
                cells[0].paragraphs[0].add_run().add_picture(str(thumb), width=Inches(0.9))
            para = cells[1].paragraphs[0]
            para.add_run(d.title).bold = True
            para.add_run(f"\n{cfg.label_of(d.category)}" + (f" | {d.brand}" if d.brand else ""))
            if d.flags:
                para.add_run("\nFlags: " + ", ".join(d.flags)).italic = True
            cells[2].text = f"{_money(d.price)} > {_money(d.sell_price)}" + (
                f"\n{d.percent_off:.0f}% off retail" if d.percent_off else "")
            cells[3].text = f"{_money(d.profit)}\nROI {d.roi:.0%}" + (
                f"\nDemand {d.demand:.0f}/100" if d.demand is not None else "")
            where = f"{d.retailer} ({d.channel})" + (f"\n{d.location}" if d.location else "")
            cells[4].text = where + (f"\n{d.url}" if d.url else "")

    review = [d for d in deals if d.status == "REVIEW"]
    if review:
        doc.add_heading("Needs a manual price check", 1)
        for d in review[:20]:
            doc.add_paragraph(f"{d.title} - {d.retailer} at {_money(d.price)} ({', '.join(d.flags)})", style="List Bullet")

    rejected = [d for d in deals if d.status == "REJECTED"][: cfg.get("reports", "rejected_in_word", default=40)]
    if rejected:
        doc.add_heading("Appendix: rejected and why", 1)
        for d in rejected:
            doc.add_paragraph(f"{d.title} - {d.retailer} at {_money(d.price)}: {'; '.join(d.reasons)}", style="List Bullet")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path
