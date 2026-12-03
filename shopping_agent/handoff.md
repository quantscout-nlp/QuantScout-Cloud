# Handoff: Shopping Agent (for the desktop Claude)

You are picking up a finished first version of a daily deal-hunting agent that was built in a cloud session. You have
access to the user's computer; the cloud session did not. Your job is to install it on their Windows machine, wire up
their keys, prove it works against live services, and fix whatever the live run reveals.

The user is a **non-developer retail-arbitrage seller** with a Shopify store. They prefer **complete files or single-step
instructions** over patch-by-hand guidance. Walk them through anything that needs a browser (key sign-ups), one step at a time.

## 1. Where everything is

| Item | Value |
|---|---|
| Repository | `quantscout-nlp/QuantScout-Cloud` |
| Branch | `claude/nice-bell-8mb6pv` |
| Pull request | #8 (the agent lives in the `shopping_agent/` folder) |
| Target folder on the user's PC | `F:\Shopping_Agent\` (copy the contents of `shopping_agent/` there) |
| Main file | `shopping_agent.py` (one script, about 2,100 lines, sections run top to bottom) |
| Settings | `config.yaml` (categories, profit rules, pricing, promo) |
| Secrets | `.env` (create from `.env.example`; never commit or print it) |
| Docs | `README.md` (setup, key walkthrough, scoring, Task Scheduler) |
| Tests | `tests/` (43 tests, all external APIs mocked) |

## 2. What it does

```
python shopping_agent.py check     # test Best Buy + Shopify keys
python shopping_agent.py scan      # research deals, score them, write Excel + Word reports   (--sample = fake data)
python shopping_agent.py upload    # rows marked approved = Y in the Excel file become DRAFT Shopify products
python shopping_agent.py promo     # captions for 7 platforms, ad copy, Google feed, 30-day calendar
python shopping_agent.py video     # shot lists + scripts (--render makes slideshows from the user's own photos)
python shopping_agent.py daily     # scan + promo + video + email; run_daily.bat wraps this for Task Scheduler
python shopping_agent.py instore-template   # creates data\instore_finds.csv for typing in store-shelf finds
```

Business goal: find discounted **Christmas items, toys (dolls, Barbies, plush, kids' cars), sneakers, winter coats,
hoodies/sweaters/pants/hats**; keep only those that clear a profit rule; let the user approve; list the approved ones on
their Shopify store as drafts; generate marketing content. Today in the cloud session was 2026-12-03, so the Christmas
window is short. Get `scan` and `upload` working first, promo and video second.

**Pipeline:** sources (Best Buy, Walmart, RedCircle/Target, Slickdeals RSS leads, in-store CSV) -> de-duplicate by UPC or
title -> history (hide repeats at the same price) -> resale lookups (eBay, Keepa) -> scoring and rejection rules ->
CPSC recall screen -> Excel (sheet per category, Y/N approval column) + Word summary -> Shopify `productSet` drafts.

## 3. Current state: what is and is not proven

**Proven (in the cloud, no real keys):**
- 43 tests pass; `pyflakes` is clean.
- Every command runs end to end on built-in sample data (`--sample`), including the Excel round trip (mark Y, read back),
  an upload dry run, slideshow rendering with ffmpeg, and the Shopify upload flow against a mocked API.
- The Shopify `productSet` input shape was checked against Shopify's live GraphQL schema (variants use `barcodes: [{type, value}]`,
  `collections: [ID]`, `inventoryItem.measurement.weight`, `inventoryQuantities` need a `locationId`).
- Shopify's current auth model was checked in Shopify's docs: new custom apps are created in the **Dev Dashboard** (the old
  "Develop apps" tokens can no longer be created), using the **client credentials grant** (Client ID + Client secret,
  24-hour token, only works when the app and store are in the same Shopify organization).

**NOT proven (no live calls have ever been made). Verify these first:**
1. **Best Buy**: request/response shape was written from memory of the public docs. Run `check`, then a real `scan`.
   The sign-up rule "free email addresses (Gmail) may be refused" came from a search summary and is unconfirmed.
2. **Shopify token endpoint**: the code POSTs form data to `https://{shop}.myshopify.com/admin/oauth/access_token`
   with `grant_type=client_credentials`. Docs confirm the grant and its parameters; the exact URL is the standard one but untested.
3. **Shopify API version**: defaults to `2026-10` in `config.yaml` (`shopify.api_version`). If rejected, pick a valid one.
4. **Shopify create**: the first real `upload` is the real test of `productSet`. There is a built-in fallback from
   `barcodes` to the older `barcode` field if the API version rejects the new one.
5. **Walmart and RedCircle** field names are parsed defensively but unverified (Walmart also needs affiliate approval).
6. **eBay**: a normal key returns *active* listing prices only. Sold prices need eBay's restricted Marketplace Insights access
   (the code uses it automatically if allowed). Resale estimates are therefore approximate.
7. **CPSC recall API** parameter and field names are unverified; the recall screen is advisory.
8. **Slickdeals RSS** URL pattern is unverified; those rows are always flagged `LEAD_ONLY`.
9. The Windows batch file and Task Scheduler steps have not been run on Windows.

## 4. First session checklist (do these in order)

1. Copy `shopping_agent/` to `F:\Shopping_Agent\` (or `git pull` the branch). Open a terminal there.
2. `python -m venv .venv`, activate it, `pip install -r requirements.txt` (Python 3.11+; 3.13 was used in the cloud).
3. `python -m pytest -q` -> expect `43 passed`. Then `python shopping_agent.py scan --sample` and open the Excel/Word files.
4. `copy .env.example .env`. Walk the user through the two keys in `README.md` section 2:
   - **Best Buy**: developer.bestbuy.com > Get API Key > activate by email > `BESTBUY_API_KEY`.
   - **Shopify**: dev.shopify.com > Create app (Start from Dev Dashboard) > release a version with scopes
     `write_products, read_products, write_inventory, read_inventory, read_locations` > install on the store >
     Settings: Client ID + secret > `SHOPIFY_STORE_DOMAIN`, `SHOPIFY_CLIENT_ID`, `SHOPIFY_CLIENT_SECRET`.
   - Let the user type the secrets into `.env` themselves, or have them paste into the file you open. Do not echo secrets into
     the chat or logs.
5. `python shopping_agent.py check`. Fix every `[FAIL]` (the README has a troubleshooting list; `shop_not_permitted` means the
   app and store are in different Shopify organizations).
6. `python shopping_agent.py scan --dry-run` (live, prints only). Read `logs\agent.log` for per-source warnings. If a source
   returns nothing or wrong prices, compare one raw API response with its parser in `shopping_agent.py` and fix it.
7. `python shopping_agent.py scan`, open the Excel file with the user, mark ONE low-risk deal `Y`, then
   `upload --dry-run`, then `upload`. Confirm the draft appears in Shopify admin with the right title, price, variants,
   inventory, SKU/barcode, tags, collection. Fix any `productSet` errors. Do not publish it.
8. Add more keys as the user gets them (eBay next, then Keepa). Re-run `scan` and compare resale numbers by hand on 3 products.
9. Set up the 7:00 AM Windows Task Scheduler job for `run_daily.bat` (README section 6) and confirm one scheduled run writes
   `logs\daily_run.log`.
10. Commit any fixes to the branch `claude/nice-bell-8mb6pv` (do not push to other branches) and update this file's section 3.

## 5. Rules that must not be relaxed

- **Drafts only.** Products are always created as `DRAFT`. Never publish or make live for the user without their explicit say-so.
- **No automated posting** to Facebook, Instagram, TikTok, Snapchat, Threads, WhatsApp or YouTube, and no logging into those
  accounts. The agent only writes captions and a calendar. (Meta's official API scheduling was deliberately not built.)
- **No scraping** of sites that forbid it. Use official APIs, affiliate feeds and licensed providers only.
- **Compare-at ("was") prices stay off** (`pricing.compare_at_mode: none`) unless the user understands Google Merchant Center and
  FTC rules require a real previous price.
- **Retailer photos and text are not copied** (`shopify.upload_retailer_images: false`; descriptions are written from facts).
- **Secrets** live only in `.env` (already in `.gitignore`). Never commit them; never print them.
- **Safety flags**: keep the CPSC recall screen on; keep `BRAND_CAUTION` and `VERIFY_SOURCING` flags so the user confirms
  resale rights and sourcing for brands like Mattel/Barbie, Lego, Disney, Nike. Do not remove rejection reasons from reports.
- **Truthful marketing**: no fake urgency, invented discounts or reviews in generated copy.

## 6. Key design decisions (so you do not undo them by accident)

- Profit = `sell - buy - sales tax - Shopify fee (2.9% + $0.30) - shipping estimate`; `sell` = market price minus 3%, rounded to
  `.99`; resale = the lower of the eBay median and the Amazon (Keepa) 90-day average, minus a 3% haircut. ROI = profit / (buy + tax).
- Reject if ROI < 30%, profit < $5, discount < 15% (when a list price is known), out of stock, restricted brand, or recall match.
  No resale data -> `REVIEW`, never auto-approved. All thresholds are in `config.yaml`.
- `REJECTED` rows are blocked from `upload` unless `--force`.
- Uploading is idempotent: skips deals already in `output\uploaded_log.csv` or whose barcode/SKU already exists in the store.
- Approvals are read from the Excel file (any sheet, column `approved` = Y, column `qty` = units per variant). Deal details come from
  `output\<date>\deals.json`, not from Excel, so edits to Excel cells do not change what is uploaded.
- Each scan writes a NEW run folder (`output\<date>`, `<date>_r02`, ...); nothing is overwritten. `upload`/`promo`/`video`
  use `active_run()`: the newest recent run whose workbook has any `approved = Y` row, else the newest run.
- History (`data\history.sqlite`) hides a deal only if it was seen on an earlier day, at the same price, with its resale lookup
  completed (`resolved = 1`). Same-day reruns hide nothing; deals past `enrich_limit` or with failed lookups stay eligible.
- Dedupe keeps an in-stock offer before comparing prices. `select_deals(limit=...)` applies the video cap AFTER approvals;
  `promo --top N` is an explicit "best N" request and ignores approvals.
- Single file by request. If you split it up later, keep the command names and `config.yaml` keys unchanged.

## 7. Known gaps and good next steps

- Verify and fix the unverified items in section 3, in that order. Add a regression test for each real-response bug you find
  (save a trimmed real response as a fixture).
- Google Shopping feed only includes products already uploaded, and has no image unless the user uploads their own photos;
  the Shopify **Google & YouTube** app is the recommended path (`promo\google_shopping_checklist.md`).
- Uploading the user's own photos to drafts is not automated (Shopify staged uploads). `photos_todo.csv` lists what is missing.
- Not built: Meta (Facebook/Instagram) scheduled posting, real in-store inventory APIs (the in-store CSV covers it), price-drop
  alerts, multi-store support.
- Possible polish: a simple launcher menu (double-click `.bat` with choices), Excel image thumbnails, per-category profit rules.

## 8. Quick troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `Missing package 'x'` | `pip install -r requirements.txt` inside the venv |
| `check`: Best Buy 403/401 | key not activated yet (check the activation email) or mistyped |
| `check`: `shop_not_permitted` | app and store in different Shopify organizations (README section 2B) |
| `check`: missing access scopes | add scopes in a new app version, release, approve the banner in Shopify admin |
| Upload: `Field ... barcodes` error | handled by automatic fallback; if it persists, set `shopify.api_version` to a supported version |
| Scan finds 0 deals | all keys missing (see `skipping source` warnings in `logs\agent.log`) or `hide_seen_unchanged` hid repeats |
| Everything rejected | thresholds too strict for the real prices: review `scoring.min_roi`, `min_profit`, shipping estimates |
| Excel shows no resale/profit | no eBay/Keepa key yet: rows land in `REVIEW` |
