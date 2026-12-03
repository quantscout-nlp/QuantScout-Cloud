# Shopping Agent

A daily deal-hunting tool for retail arbitrage. It researches sale prices online and from your in-store finds, works out
the profit after fees, gives you a sortable Excel file and a Word summary, uploads the deals **you approve** to Shopify as
**drafts**, and writes the captions, ads, calendar and video plans to promote them.

```
scan  ->  Excel + Word  ->  you mark Y  ->  upload (DRAFT)  ->  promo + video plans
```

Nothing goes live on Shopify and nothing posts to social media without you.

## 1. Try it in 2 minutes (no keys needed)

```
cd F:\Shopping_Agent                (or wherever you copy this folder)
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py scan --sample
```

Open `output\<today>\deals_<today>.xlsx` and `top_deals_<today>.docx`. The sample uses made-up products so you can see
every report. Then try `python main.py promo` and `python main.py video`.

## 2. Add your keys

```
copy .env.example .env      (then edit .env)
```

Sources with no key are skipped with a warning, so start with what you have.

| Key | What it gives you | Cost | Where |
|---|---|---|---|
| `SHOPIFY_STORE_DOMAIN`, `SHOPIFY_ADMIN_TOKEN` | needed for `upload` | free | Shopify admin > Settings > Apps and sales channels > Develop apps > Create an app > Admin API scopes: `write_products`, `read_products`, `read_locations`, `write_inventory` > Install > copy the Admin API access token |
| `BESTBUY_API_KEY` | sale prices, UPCs | free | developer.bestbuy.com |
| `WALMART_CONSUMER_ID` + private key file | sale prices, UPCs | free, needs approval | Walmart affiliate program (Impact); save the private key as `walmart_private_key.pem` |
| `REDCIRCLE_API_KEY` | Target prices | paid, free trial | redcircleapi.com |
| `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` | resale price estimate | free | developer.ebay.com (production keyset) |
| `KEEPA_API_KEY` | Amazon price and sales rank (needs a UPC) | paid | keepa.com |
| `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `REPORT_TO` | email the reports | free | Google Account > Security > App passwords |

**Minimum useful setup:** Best Buy + eBay. Add Keepa when you want Amazon prices and demand ranking.

## 3. Every day

```
python main.py scan                  # research + reports
```
1. Open the Excel file. Sort and filter with the header arrows. Each category has its own sheet.
2. In column **A** set `approved` to **Y** on the deals you will buy. Column **B** `qty` = units per size/variant.
3. Save, then:
```
python main.py upload --dry-run      # preview what would be created
python main.py upload                # create DRAFT products in Shopify
python main.py promo                 # captions, ad copy, calendar, Google feed
python main.py video                 # shot lists and scripts
```
Or do the research half in one go with `python main.py daily` (scan + promo + video + email).

| Command | What it does |
|---|---|
| `scan [--sample] [--dry-run] [--only dolls,sneakers]` | find, score, report |
| `upload [--file x.xlsx] [--dry-run] [--force]` | approved rows to Shopify as drafts |
| `promo [--top N]` | website copy, 7-platform captions, ads, Google feed, 30-day calendar |
| `video [--render]` | shot lists, scripts, thumbnails; `--render` makes slideshows from `photos\<deal_id>\` |
| `daily [--no-email]` | scan + promo + video + email |
| `instore-template` | creates `data\instore_finds.csv` for store finds |

### In-store deals
Most stores publish no clearance feed, so type what you find on the shelf into `data\instore_finds.csv`
(run `python main.py instore-template` first). Each row is scored like an online deal. A UPC makes the resale
estimate far more accurate: scan the barcode with your phone camera.

## 4. How a deal is scored

```
resale   = min(eBay median, Amazon price) x (1 - 3%)       (config: scoring.resale_basis, resale_haircut)
sell     = resale x (1 - 3%), rounded to .99               (config: pricing.undercut_pct)
profit   = sell - buy - sales tax - Shopify fee (2.9% + $0.30) - shipping estimate
ROI      = profit / (buy + tax)
```
**Rejected** (with the reason shown): ROI under 30%, profit under $5, discount under 15%, out of stock, brand on your
restricted list, or a possible CPSC recall match. **Review**: no resale data was found, so no profit can be computed.
**Approvable**: passes everything. All thresholds live in `config.yaml`.

Flags worth reading: `BRAND_CAUTION` and `VERIFY_SOURCING` (confirm you may resell it; counterfeit and brand-enforcement
risk), `LEAD_ONLY` (headline from a deal feed, verify it), `MARKET_APPROX` (resale matched by title, not barcode),
`NO_UPC`.

## 5. Things you should know

- **eBay sold prices are restricted.** A normal developer key reads *active* listings, so the resale estimate uses the
  median active price. If eBay approves you for Marketplace Insights, sold prices are used automatically.
- **Compare-at ("was") prices are off by default** (`pricing.compare_at_mode: none`). Google Merchant Center and FTC rules
  say a strike-through price must be a real price. Change it only if you can back it up.
- **Retailer photos are not uploaded** (`shopify.upload_retailer_images: false`). Add your own photos to each draft;
  `photos_todo.csv` lists them. Product text is written from facts, not copied.
- **Drafts only.** `status` is always `DRAFT`. Publish in Shopify after checking photos and price.
- **Duplicate protection:** a product is skipped if its barcode or SKU is already in your store or in `output\uploaded_log.csv`.
- **Recall check is advisory.** It searches the CPSC recall database by product words and UPC. A clean result is not a
  guarantee: check cpsc.gov before buying toys and baby items.
- **Posting is manual.** The agent writes captions and a calendar; you post them. Automating logins to Facebook, Instagram,
  TikTok or Snapchat violates their terms and can get your accounts banned. (Official scheduling, such as Meta's Business
  Suite, accepts the CSV content.)
- **Hidden repeats:** deals you already saw at the same price are hidden so each day shows what is new.
  Turn off with `scoring.hide_seen_unchanged: false`.
- **API field names** for Walmart and RedCircle are parsed defensively but were written from their public docs. If a
  source returns nothing, check `logs\agent.log`, then compare one raw response with the parser in `agent\sources\`.
- **Shopify API version** defaults to `2026-10` (`shopify.api_version`). If Shopify says the version is invalid, set one
  from shopify.dev/docs/api/usage/versioning.

## 6. Run it every morning (Windows Task Scheduler)

1. Press Start, type **Task Scheduler**, open it.
2. **Create Basic Task** > name `Shopping Agent` > Trigger **Daily** at 7:00 AM.
3. Action **Start a program** > Program/script: `F:\Shopping_Agent\run_daily.bat` > Finish.
4. Right-click the task > Properties > tick **Run whether user is logged on or not** and **Wake the computer** if needed.
5. Check `logs\daily_run.log` and `logs\agent.log` after the first run.

## 7. Folder map

```
main.py            command line               config.yaml   all settings (categories, rules, pricing)
.env               your keys (never shared)   data\         in-store CSV, history database
agent\sources\     one file per deal source   agent\market\ eBay and Keepa resale lookups
agent\scoring.py   profit maths and rules     agent\shopify.py   draft product upload
agent\reports\     Excel, Word, email         agent\promo\, agent\video\   promotion and video plans
output\<date>\     deals.json, Excel, Word, promo\, video\      output\uploaded_log.csv   every product created
tests\             python -m pytest
```

Add a source: copy `agent\sources\bestbuy.py`, return `Deal` objects from `search()`, and add the class to the list in
`agent\pipeline.py:build_sources`.
