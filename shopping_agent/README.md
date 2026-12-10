# Shopping Agent

One script, `shopping_agent.py`, for daily retail-arbitrage deal hunting. It researches sale prices online and from your
in-store finds, works out the profit after fees, gives you a sortable Excel file and a Word summary, uploads the deals
**you approve** to Shopify as **drafts**, and writes the captions, ads, calendar and video plans to promote them.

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
python shopping_agent.py scan --sample
```

Open `output\<today>\deals_<today>.xlsx` and `top_deals_<today>.docx`. The sample uses made-up products so you can see
every report. Then try `python shopping_agent.py promo` and `python shopping_agent.py video`.

## 2. Get your keys (start with these two)

```
copy .env.example .env      (then open .env in Notepad and fill in the lines below)
python shopping_agent.py check
```
`check` tests your Best Buy and Shopify keys and tells you what is wrong. Sources with no key are skipped, so add the rest later.

### A. Best Buy key (free)
1. Go to **developer.bestbuy.com** and choose **Get API Key** (sign-in page: developer.bestbuy.com/login).
2. Register with your email. Best Buy emails you instructions to **activate** the key. Click the link.
3. Paste the key into `.env`:  `BESTBUY_API_KEY=your-key`
4. If sign-up refuses a Gmail/Yahoo address: Best Buy has said it does not give new keys to free-email addresses.
   Use an address on your own domain (for example `you@your-website.com`). *This rule was reported in a Best Buy
   developer post I could not open; try it and see.*

### B. Shopify credentials (free)
Shopify no longer lets you create the old "Develop apps" custom apps in the store admin. New apps are made in the
**Dev Dashboard**, and they give you a **Client ID** and **Client secret** instead of a `shpat_` token.

1. Sign in at **dev.shopify.com** with the same account that owns your store.
2. **Apps > Create app > Start from Dev Dashboard**. Name it `Shopping Agent` and click **Create**.
3. On the **Versions** page: leave *App URL* as it is, leave *Allowed redirection URLs* **empty**, and under **Scopes** add
   `write_products, read_products, write_inventory, read_inventory, read_locations`. Click **Release**.
4. **Install** the app on your store (from the app's page, choose your store and approve the scopes).
   Your store must be in the same Shopify organization as the app. If your store is not offered, see Troubleshooting.
5. Open the app's **Settings** page and copy the **Client ID** and **Client secret**.
6. In `.env`:
   ```
   SHOPIFY_STORE_DOMAIN=your-store.myshopify.com     (the myshopify.com address, not your custom domain)
   SHOPIFY_CLIENT_ID=...
   SHOPIFY_CLIENT_SECRET=...
   ```
   The script requests a token itself and renews it every 24 hours. If you already have an older admin-created custom
   app, put its `shpat_...` token in `SHOPIFY_ADMIN_TOKEN` instead.
7. Run `python shopping_agent.py check`. You want to see your store name, an inventory location, and the scopes.

**Troubleshooting**
- `shop_not_permitted`: the app and store are in different Shopify organizations. In the Dev Dashboard, open **Dev stores**:
  your store must be listed there. If it is not, ask Shopify support to move it, or use an older admin-created app token.
- `missing access scopes`: in the Dev Dashboard click **Create version**, add the scopes, **Release**, then open the app in
  your Shopify admin and approve the **New access requested** banner.
- `401` or `invalid_client`: re-copy the Client ID and secret (no spaces) and confirm the app is installed.

### C. Other keys (add when ready)

| Key | What it gives you | Cost | Where |
|---|---|---|---|
| `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` | resale price estimate | free | developer.ebay.com (production keyset) |
| `KEEPA_API_KEY` | Amazon price and sales rank (needs a UPC) | paid | keepa.com |
| `WALMART_CONSUMER_ID` + private key file | sale prices, UPCs | free, needs approval | Walmart affiliate program (Impact); save the private key as `walmart_private_key.pem` |
| `REDCIRCLE_API_KEY` | Target prices | paid, free trial | redcircleapi.com |
| `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `REPORT_TO` | email the reports | free | Google Account > Security > App passwords |

**Minimum useful setup:** Best Buy + eBay. Add Keepa when you want Amazon prices and demand ranking.

## 3. Every day

```
python shopping_agent.py scan                  # research + reports
```
1. Open the Excel file. Sort and filter with the header arrows. Each category has its own sheet.
2. In column **A** set `approved` to **Y** on the deals you will buy. Column **B** `qty` = units per size/variant.
3. Save, then:
```
python shopping_agent.py upload --dry-run      # preview what would be created
python shopping_agent.py upload                # create DRAFT products in Shopify
python shopping_agent.py promo                 # captions, ad copy, calendar, Google feed
python shopping_agent.py video                 # shot lists and scripts
```
Or do the research half in one go with `python shopping_agent.py daily` (scan + promo + video + email).

| Command | What it does |
|---|---|
| `check` | test your Best Buy and Shopify keys |
| `scan [--sample] [--dry-run] [--only dolls,sneakers]` | find, score, report |
| `upload [--file x.xlsx] [--dry-run] [--force]` | approved rows to Shopify as drafts |
| `promo [--top N]` | website copy, 7-platform captions, ads, Google feed, 30-day calendar |
| `video [--render]` | shot lists, scripts, thumbnails; `--render` makes slideshows from `photos\<deal_id>\` |
| `daily [--no-email]` | scan + promo + video + email |
| `instore-template` | creates `data\instore_finds.csv` for store finds |

### In-store deals
Most stores publish no clearance feed, so type what you find on the shelf into `data\instore_finds.csv`
(run `python shopping_agent.py instore-template` first). Each row is scored like an online deal. A UPC makes the resale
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
- **Drafts only.** Products are always created as `DRAFT`. Publish in Shopify after checking photos and price.
- **Duplicate protection:** a product is skipped if its barcode or SKU is already in your store or in `output\uploaded_log.csv`.
- **Recall check is advisory.** It searches the CPSC recall database by product words and UPC. A clean result is not a
  guarantee: check cpsc.gov before buying toys and baby items.
- **Posting is manual.** The agent writes captions and a calendar; you post them. Automating logins to Facebook, Instagram,
  TikTok or Snapchat violates their terms and can get your accounts banned.
- **Reruns are safe.** Every scan writes a new folder (`output\2026-12-03`, then `..._r02`, `..._r03`), so a second scan
  never overwrites a workbook you already marked. `upload`, `promo` and `video` use the newest run that has `approved = Y`
  rows (or the newest run if none do); `upload --file path\to\deals.xlsx` picks one explicitly.
- **Hidden repeats:** a deal is hidden only if you saw it on an **earlier day**, at the **same price**, and its resale lookup
  **finished**. Scanning twice in one day shows everything both times. Deals past the `enrich_limit` or hit by an API
  failure stay eligible until they get a lookup. Turn hiding off with `scoring.hide_seen_unchanged: false`.
- **Duplicates across stores:** when two retailers sell the same product, the agent keeps an in-stock offer first, then the cheaper one.
- **API field names** for Walmart and RedCircle are parsed defensively but were written from their public docs. If a
  source returns nothing, check `logs\agent.log`, then compare one raw response with the parser in `shopping_agent.py`.
- **Shopify API version** defaults to `2026-10` (`shopify.api_version` in `config.yaml`). If Shopify says the version is
  invalid, set one from shopify.dev/docs/api/usage/versioning.

## 6. Run it every morning (Windows Task Scheduler)

1. Press Start, type **Task Scheduler**, open it.
2. **Create Basic Task** > name `Shopping Agent` > Trigger **Daily** at 7:00 AM.
3. Action **Start a program** > Program/script: `F:\Shopping_Agent\run_daily.bat` > Finish.
4. Right-click the task > Properties > tick **Run whether user is logged on or not** and **Wake the computer** if needed.
5. Check `logs\daily_run.log` and `logs\agent.log` after the first run.

## 7. Files

```
shopping_agent.py  the whole agent (one script)      config.yaml   all settings (categories, rules, pricing)
.env               your keys (never shared)          run_daily.bat Task Scheduler launcher
data\              in-store CSV, history database    output\<date>\ deals.json, Excel, Word, promo\, video\
output\uploaded_log.csv   every product created      tests\        python -m pytest
```

Inside `shopping_agent.py` the sections run top to bottom: config, deal sources, resale lookups, scoring, reports,
Shopify, promo, video, then the command line at the bottom. To add a source, copy the `BestBuySource` class, return
`Deal` objects from `search()`, and add the class to the list in `build_sources`.
