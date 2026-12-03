#!/usr/bin/env python3
"""Shopping Agent command line.

  python main.py scan                 research deals, score them, write Excel + Word reports
  python main.py scan --sample        same, with built-in fake data (no API keys needed)
  python main.py scan --dry-run       print results only; write no files and no history
  python main.py upload               push rows you marked approved = Y to Shopify as DRAFT products
  python main.py promo                captions, ad copy, Google feed, 30-day calendar
  python main.py video                shot lists and scripts (add --render for photo slideshows)
  python main.py daily                scan + promo + video + email the reports
  python main.py instore-template     create data/instore_finds.csv for typing in store finds
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from agent.config import load_config


def setup_logging(cfg) -> None:
    log_dir = cfg.path("logs")
    log_dir.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(log_dir / "agent.log", encoding="utf-8"), logging.StreamHandler()):
        h.setFormatter(fmt)
        root.addHandler(h)


def latest_run_dir(cfg) -> Path | None:
    runs = sorted(p for p in cfg.path("output").glob("20*") if (p / "deals.json").exists()) if cfg.path("output").exists() else []
    return runs[-1] if runs else None


def print_summary(result, limit: int = 12) -> None:
    c = result.counts
    print(f"\n{len(result.deals)} deals: {c.get('APPROVABLE', 0)} approvable, {c.get('REVIEW', 0)} need review, "
          f"{c.get('REJECTED', 0)} rejected ({result.hidden_seen} hidden: seen before, same price)")
    if result.skipped_sources:
        print("Skipped sources: " + "; ".join(result.skipped_sources))
    top = [d for d in result.deals if d.status == "APPROVABLE"][:limit]
    if top:
        print(f"\n{'Profit':>8} {'ROI':>5}  {'Buy':>7} {'Sell':>7}  Deal")
        for d in top:
            print(f"{d.profit:>8.2f} {d.roi:>5.0%}  {d.price:>7.2f} {d.sell_price:>7.2f}  {d.title[:48]} ({d.retailer})")
    for label, path in (("Excel", result.xlsx), ("Word ", result.docx)):
        if path:
            print(f"{label}: {path}")


def cmd_scan(cfg, args):
    from agent.pipeline import run_scan
    result = run_scan(cfg, sample=args.sample, dry_run=args.dry_run,
                      only=args.only.split(",") if args.only else None)
    print_summary(result)
    if args.dry_run:
        print("\n(dry run: nothing was saved)")
    return result


def cmd_upload(cfg, args):
    from agent.models import load_deals
    from agent.reports.excel import read_approvals
    from agent.shopify import ShopifyClient, upload_deals
    run = Path(args.file).parent if args.file else latest_run_dir(cfg)
    if not run:
        sys.exit("No scan output found. Run: python main.py scan")
    xlsx = Path(args.file) if args.file else sorted(run.glob("deals_*.xlsx"))[-1]
    approvals = read_approvals(xlsx)
    by_id = {d.deal_id: d for d in load_deals(run / "deals.json")}
    chosen = [(by_id[i], q) for i, q in approvals.items() if i in by_id]
    print(f"{xlsx.name}: {len(chosen)} rows marked approved = Y")
    if not chosen:
        print("Open the Excel file, set approved = Y on the deals you want, save, and run this again.")
        return
    client = ShopifyClient(cfg, dry_run=args.dry_run)
    upload_deals(client, cfg, chosen, run, force=args.force)


def cmd_promo(cfg, args):
    from agent.promo.generate import generate_promo
    run = latest_run_dir(cfg)
    if not run:
        sys.exit("No scan output found. Run: python main.py scan")
    out = generate_promo(cfg, run, top_n=args.top)
    print(f"Promotion files written to {out}")


def cmd_video(cfg, args):
    from agent.video.plans import generate_video_plans
    run = latest_run_dir(cfg)
    if not run:
        sys.exit("No scan output found. Run: python main.py scan")
    out = generate_video_plans(cfg, run, render=args.render or cfg.get("video", "render_slideshows", default=False))
    print(f"Video plans written to {out}")


def cmd_daily(cfg, args):
    from agent.reports.emailer import send_report
    result = cmd_scan(cfg, args)
    if args.dry_run or not result.out_dir:
        return
    cmd_promo(cfg, argparse.Namespace(top=None))
    cmd_video(cfg, argparse.Namespace(render=False))
    if not args.no_email:
        c = result.counts
        body = (f"{c.get('APPROVABLE', 0)} approvable deals, {c.get('REVIEW', 0)} to review, {c.get('REJECTED', 0)} rejected.\n"
                "Open the Excel file, mark approved = Y, then run: python main.py upload")
        send_report(cfg, f"Daily deals: {c.get('APPROVABLE', 0)} approvable", body, [result.xlsx, result.docx])


def cmd_instore(cfg, args):
    from agent.sources.instore import InStoreSource, write_template
    path = InStoreSource(cfg).path
    print(f"Created {path}" if write_template(path) else f"{path} already exists")


def main(argv=None):
    p = argparse.ArgumentParser(description="Daily deal-hunting agent", formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog=__doc__)
    p.add_argument("--config", help="path to config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("scan", "daily"):
        s = sub.add_parser(name)
        s.add_argument("--sample", action="store_true", help="use built-in fake data")
        s.add_argument("--dry-run", action="store_true", help="print only; save nothing")
        s.add_argument("--only", help="comma-separated category keys, e.g. dolls,sneakers")
        if name == "daily":
            s.add_argument("--no-email", action="store_true")
    s = sub.add_parser("upload")
    s.add_argument("--file", help="a specific deals_*.xlsx (default: latest scan)")
    s.add_argument("--dry-run", action="store_true", help="show what would be created; call nothing")
    s.add_argument("--force", action="store_true", help="allow REJECTED rows you marked Y (not recommended)")
    s = sub.add_parser("promo")
    s.add_argument("--top", type=int, help="how many top deals to feature (default: approved + top 10)")
    s = sub.add_parser("video")
    s.add_argument("--render", action="store_true", help="also render slideshow videos from photos/<deal_id>/")
    sub.add_parser("instore-template")
    args = p.parse_args(argv)

    cfg = load_config(args.config)
    setup_logging(cfg)
    {"scan": cmd_scan, "upload": cmd_upload, "promo": cmd_promo, "video": cmd_video,
     "daily": cmd_daily, "instore-template": cmd_instore}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
