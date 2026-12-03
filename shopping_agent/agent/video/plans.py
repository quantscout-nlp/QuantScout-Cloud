"""Short-form video shot lists and scripts, plus optional photo slideshows (your own photos only)."""
from __future__ import annotations

import csv
import logging
from pathlib import Path

from .. import listing
from ..promo.content import DISPLAY, captions
from ..selection import product_links, select_deals

log = logging.getLogger("agent.video")

SHOTS = {  # (shot type, seconds, on-screen text, voiceover)
    "toy": [("Hook: product in hand, big smile", 2, "Gift idea!", "Looking for a gift kids will actually play with?"),
            ("Unboxing reveal", 3, "Look what's inside", "Open it up and here is what you get."),
            ("Hands-on play demo", 4, "Ready to play", "Here it is in action."),
            ("Detail close-ups of the best parts", 3, "{brand}", "Check out these details."),
            ("Size reference next to a familiar object", 3, "Real size", "This is how big it really is."),
            ("Price card + call to action", 3, "{price} - link in bio", "Find it in our store. Link in bio.")],
    "seasonal": [("Hook: finished display, lights on", 2, "Holiday find", "Want an easy way to add holiday cheer?"),
                 ("Unwrap / unbox", 3, "Just opened", "Here is what comes in the box."),
                 ("Set up step by step (time-lapse)", 4, "Quick setup", "It sets up in minutes."),
                 ("Close-up of detail and finish", 3, "Up close", "Look at the detail."),
                 ("Wrapped as a gift", 3, "Gift-ready", "It makes an easy gift."),
                 ("Price card + call to action", 3, "{price} - link in bio", "Grab it in our store. Link in bio.")],
    "footwear": [("Hook: on-feet walking shot", 2, "Sneaker find", "Check out these sneakers."),
                 ("Side profile and heel", 3, "{brand}", "Clean look from every angle."),
                 ("Sole and tread close-up", 3, "Grip and comfort", "Here is the sole."),
                 ("Lacing and tongue detail", 3, "Details", "Nice details inside and out."),
                 ("Two outfit pairings", 4, "Style it 2 ways", "Easy to style two ways."),
                 ("Price card + call to action", 3, "{price} - link in bio", "Find your size in our store. Link in bio.")],
    "apparel": [("Hook: try-on, turn to camera", 2, "Cozy-season find", "This is the layer you need this winter."),
                ("Fabric close-up (touch the material)", 3, "Soft and warm", "Feel the fabric."),
                ("Tag and size chart", 3, "Sizes in the store", "Check the size options."),
                ("Style it two ways (jeans / joggers)", 4, "Style 2 ways", "Dress it up or down."),
                ("Movement shot (zip up, walk, hood up)", 3, "Easy to wear", "Moves with you."),
                ("Price card + call to action", 3, "{price} - link in bio", "Shop it in our store. Link in bio.")],
}
THUMBS = ["Close-up of the product with big text: the price", "Before-you-buy angle: product next to a hand for scale",
          "Bright background, product centered, 3 words max"]


def _plan_md(deal, cfg, link: str) -> str:
    kind = cfg.kind_of(deal.category)
    price = f"${deal.sell_price:,.2f}"
    shots = SHOTS.get(kind, SHOTS["toy"])
    total = sum(s[1] for s in shots)
    cap = captions(deal, cfg, link)
    lines = [f"# Video plan: {listing.clean_title(deal)}", f"_deal {deal.deal_id} | {price} | {cfg.label_of(deal.category)}_", "",
             "## Vertical cut (TikTok, Instagram Reels, YouTube Shorts, Snapchat Spotlight, Facebook Reels)",
             f"Spec: 1080x1920, 9:16, 30 fps, about {total} seconds, captions on-screen, first 2 seconds = the hook.", "",
             "| # | Shot | Sec | On-screen text | Voiceover |", "|---|------|-----|----------------|-----------|"]
    for i, (shot, sec, text, vo) in enumerate(shots, 1):
        lines.append(f"| {i} | {shot} | {sec} | {text.format(price=price, brand=deal.brand or 'Brand name')} | {vo} |")
    lines += ["", "### Script (read aloud)", "> " + " ".join(s[3] for s in shots), "",
              "## YouTube long cut (16:9, 60-90 seconds)",
              "1. Hook and what it is (0-8s)\n2. Full look: all angles (8-30s)\n3. Details and size/fit (30-55s)\n"
              "4. Who it is for / gift idea (55-70s)\n5. Price and where to buy (70-80s)", "",
              "## Thumbnail ideas"] + [f"- {t}" for t in THUMBS] + ["", "## Captions"]
    for p in ("tiktok", "instagram", "snapchat", "youtube", "facebook"):
        lines += [f"**{DISPLAY[p]}**", "```", cap[p]["text"], "```"]
    times = cfg.get("promo", "best_times", default={}) or {}
    lines += ["", "## Posting times to start with",
              "  ".join(f"{p}: {t}" for p, t in times.items()) + "  (test and adjust using each platform's analytics)",
              "", "## Reminders", "- Film your own footage of the product you actually bought. Do not reuse retailer videos or photos.",
              "- Only state facts you can show: the price, size, what is in the box. No invented discounts or reviews."]
    return "\n".join(lines)


def _font(size: int):
    from PIL import ImageFont
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def render_slideshow(deal, cfg, photos_dir: Path, out_file: Path) -> bool:
    import shutil
    import subprocess
    import tempfile
    from PIL import Image, ImageDraw, ImageOps
    photos = sorted(p for p in photos_dir.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not photos or not shutil.which("ffmpeg"):
        return False
    price = f"${deal.sell_price:,.2f}"
    captions_ = [listing.clean_title(deal, 40)] + [""] * (len(photos) - 1)
    captions_[-1] = f"{price} - link in bio" if len(photos) > 1 else f"{listing.clean_title(deal, 30)} {price}"
    with tempfile.TemporaryDirectory() as tmp:
        for i, (photo, text) in enumerate(zip(photos, captions_), 1):
            img = ImageOps.fit(Image.open(photo).convert("RGB"), (1080, 1920))
            draw = ImageDraw.Draw(img, "RGBA")
            if text:
                draw.rectangle([0, 1560, 1080, 1800], fill=(0, 0, 0, 150))
                draw.text((540, 1680), text, font=_font(64), fill="white", anchor="mm")
            img.save(Path(tmp) / f"f_{i:03d}.png")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", "1/2.5", "-i", str(Path(tmp) / "f_%03d.png"),
               "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", str(out_file)]
        return subprocess.run(cmd).returncode == 0


def generate_video_plans(cfg, run_dir: Path, render: bool = False) -> Path:
    out = run_dir / "video"
    out.mkdir(exist_ok=True)
    deals = select_deals(cfg, run_dir, cfg.get("video", "top_n", default=5))
    links = product_links(cfg)
    index = []
    for d in deals:
        name = f"{d.deal_id}_{listing.slug(listing.clean_title(d, 30))[:30].lower()}.md"
        (out / name).write_text(_plan_md(d, cfg, links.get(d.deal_id, {}).get("url", "")), encoding="utf-8")
        status = "plan only"
        if render:
            ok = render_slideshow(d, cfg, cfg.path("photos", d.deal_id), out / f"{d.deal_id}_slideshow.mp4")
            status = "slideshow rendered" if ok else f"no photos in photos/{d.deal_id}/ (or ffmpeg missing)"
        index.append([d.deal_id, listing.clean_title(d), name, status])
    with (out / "video_index.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["deal_id", "product", "plan_file", "status"], *index])
    return out
