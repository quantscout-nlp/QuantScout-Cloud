# Claude Code Prompt: Daily Deal-Hunting & Store-Promotion Agent

> **How to use:** Copy everything inside the code block below and paste it into Claude Code. Fill in the `[BRACKETS]` first (store domain, city/ZIP).

```text
Build me a Python "Shopping Agent" that I run every day. It researches online and
in-store sale deals, scores them for resale profit, gives me sortable Excel and
Word reports, uploads the deals I approve to my Shopify store as DRAFT products,
and generates promotion content (captions, ad copy, video shot lists) for my
website and social channels.

## 1. Context
- I run a retail-arbitrage business on Shopify: I buy discounted items and resell them.
- My store: [YOUR-STORE].myshopify.com / [YOUR-WEBSITE.com]
- My location for in-store deals: [CITY, STATE, ZIP]
- Platform: Windows, Python 3.11+, project folder F:\Shopping_Agent\
- All credentials go in a .env file (never hardcode; add .env to .gitignore).
- I prefer complete, runnable files, not patch instructions.
- I am not a developer: give me a README with copy-paste setup steps.

## 2. Product categories to research
A. Christmas / seasonal: gadgets, gifts, decor, ornaments, artifacts, lights
B. Toys: dolls, baby dolls, Barbies, stuffed animals/plush, kids' ride-on and
   toy cars (die-cast, RC), general toys
C. Footwear: men's and women's sneakers
D. Apparel: winter coats, pants, hoodies, sweaters, sweatshirts, hats
   (men's and women's)
Keep categories, keywords, and brands in config.yaml so I can edit them.

## 3. Deal discovery (online + in-store)
- Use official APIs, affiliate/product feeds, RSS/deal feeds, and licensed data
  providers. Do NOT scrape sites whose terms forbid it. One module per source
  behind a common interface; skip any source with no key and log a warning.
- Online sources to support (start with the ones I have keys for):
  Walmart Affiliate API, Best Buy Products API, eBay Browse API (sold prices),
  Keepa (Amazon price history and rank), a deal-feed source (e.g. Slickdeals RSS),
  and a licensed retail-data provider for Target/Home Depot/etc. (e.g. RedCircle).
- In-store sources: use store-locator + store-inventory/clearance data where an
  API exists (Walmart, Best Buy, Target via provider). Where none exists, create
  an "in-store finds" CSV/phone-friendly form I can fill in by hand
  (store, item, UPC, shelf price, clearance price, quantity seen, photo path) and
  have the agent score those rows the same way as online deals.
- Capture for each deal: title, brand, category, retailer, online/in-store,
  store location, URL, image URL, UPC/EAN, size/colors if apparel, current price,
  original price, % off, stock status, timestamp.

## 4. Review and scoring
- Estimate resale price from eBay sold listings and Amazon price (Keepa).
- Profit = resale price - buy cost - Shopify fees (~2.9% + $0.30) - est. shipping - tax.
  Fee/shipping/markup assumptions live in config.yaml.
- Calculate ROI %, profit, and a demand score (sales rank, sold-listing count).
- Auto-REJECT (with reason shown) if: ROI < MIN_ROI (default 30%), profit <
  MIN_PROFIT (default $5), out of stock, appears on a CPSC recall list
  (CPSC Recalls API; important for toys), or the brand is in a
  "restricted_brands" list in config.yaml (brands that may need authorization).
- Flag apparel/shoes for authenticity risk (brand-name sneakers) and require me
  to confirm sourcing before upload.
- De-duplicate by UPC, else by normalized title. Keep a history file
  (data/history.sqlite) so I can see price changes and not re-review old deals.

## 5. Reports I receive every day
- Excel (.xlsx, via openpyxl): sortable and filterable, frozen header row, one
  sheet per category plus an "All Deals" sheet. Columns: approved (Y/N dropdown),
  title, brand, category, retailer, online/in-store, location, buy price, resale
  price, profit, ROI %, demand score, % off, stock, link, image, status/rejection
  reason. Use conditional formatting (green = high ROI, red = rejected).
- Word (.docx, via python-docx): a readable "Top Deals" summary with images, prices,
  profit, links, and the top 25 deals per run, plus rejected-and-why appendix.
- Save to output/YYYY-MM-DD/. Optionally email both files to me through Gmail
  SMTP (app password in .env).

## 6. Shopify upload (approved rows only)
- Read the Excel file after I mark approved = Y. Upload only those rows.
- Use the Shopify Admin GraphQL API (productSet/productCreate) with the store
  domain and access token from .env.
- Create everything as DRAFT. Never publish automatically.
- For each product: original SEO title and description (never copy retailer
  text), selling price from markup rules, compare-at price, SKU, barcode (UPC),
  weight, inventory quantity (what I bought), variants for size/color (apparel
  and shoes), tags (e.g. "christmas-2026", category, "gift"), and collection.
- Check for existing barcode/SKU first so it never creates duplicates.
- Use my own photos; do not upload retailer images unless I enable a flag in
  config.yaml. Add a TODO list of products still missing photos.
- Log created product IDs to output/uploaded_log.csv.

## 7. Promotion content generator
For each uploaded (or approved) product, and for the day's top deals, generate
ready-to-post content into output/YYYY-MM-DD/promo/:
- Website: SEO title/meta description, product blurb, and a "Daily Deals" /
  "Christmas Gift Guide" collection description.
- Google Shopping: product feed file (Google Merchant Center format) built from
  my Shopify products, plus a short checklist for connecting the Google & YouTube
  Shopify app.
- Social captions and hashtags tailored to each platform:
  Facebook, Instagram, Snapchat, TikTok, Threads, WhatsApp (broadcast/status
  message text and a catalog-link message), plus YouTube titles/descriptions.
- Ad copy variants (3 per product) with clear calls to action.
- A 30-day content calendar (CSV) that spreads posts across platforms.
- Use only claims that are true (no fake urgency, no "before/after" price claims
  I can't back up, no fake reviews). Include FTC-safe wording.
- Posting: generate content and a calendar only. Do NOT auto-post. Where a
  platform's official API makes scheduling possible (Meta Graph API for
  Facebook/Instagram), add it as an optional module behind a flag, and ask me
  before enabling it. Never log into accounts with passwords or automate the
  apps themselves.

## 8. Video shot lists (YouTube, TikTok, Facebook, Snapchat, Instagram)
For each top deal, create a short-form video plan in output/YYYY-MM-DD/video/:
- A shot list: 5 to 8 shots with shot type (close-up, unboxing, hands-on,
  try-on, before/after), duration, on-screen text, and voiceover line.
- A 15 to 30 second script with a hook in the first 2 seconds, and a CTA.
- Vertical (9:16) specs for Reels/TikTok/Shorts/Snapchat and a longer 16:9
  version outline for YouTube.
- Thumbnail ideas, caption, hashtags, and posting-time suggestions.
- Optional (flag off by default): render simple slideshow-style videos from my
  own product photos with ffmpeg or moviepy, with text overlays.

## 9. Daily workflow / CLI
    python main.py scan             # research online + in-store, score, write reports
    python main.py scan --dry-run   # test without saving
    python main.py upload           # push approved rows to Shopify as drafts
    python main.py promo            # generate captions, ads, calendar, video plans
    python main.py daily            # scan + promo, then email me the reports
- Include a Windows Task Scheduler setup guide so "daily" runs automatically
  each morning.

## 10. Engineering requirements
- Retries with backoff; respect API rate limits; per-source error handling so
  one failure doesn't stop the run.
- Log to logs/agent.log.
- requirements.txt, .env.example listing every key and where to get it,
  config.yaml with defaults, and a README.
- Basic tests for profit math, de-duplication, and the Excel output.
- Keep the code modular: sources/, scoring/, reports/, shopify/, promo/, video/.

## 11. Before you write code
1. Show me the planned file structure.
2. List every API/source you will use and the keys I need to get.
3. Tell me what you can't do through an official channel and how you will handle it.
Then build it, starting with `scan` and the Excel/Word reports first, `upload`
second, and `promo` and `video` last.
```

---

## Notes (not part of the prompt)

- **Why official APIs:** Amazon, Walmart, Target, and most big retailers block scrapers and forbid it in their terms. API-based tools keep working and won't get your accounts flagged.
- **Brand and safety checks:** Toy recalls (CPSC), restricted brands, and sneaker authenticity are built in to protect your Shopify store and Google Merchant account from suspensions.
- **You stay in control:** Nothing goes live on Shopify without your approval, and nothing posts to social media automatically.
- **Keys to gather first:** Shopify Admin API token, eBay developer key, Walmart affiliate key, Best Buy key, Keepa key (paid), Gmail app password. Tell Claude Code which you already have.
- **Timing:** Christmas selling is almost over, so run `scan` and `upload` first. Seasonal items will also be worth stocking for post-Christmas clearance.
