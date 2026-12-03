import csv
import json

import shopping_agent as shopify
from shopping_agent import Deal
from shopping_agent import run_scan
from shopping_agent import generate_promo
from shopping_agent import read_approvals
from shopping_agent import generate_video_plans
from openpyxl import load_workbook


def scan(cfg):
    return run_scan(cfg, sample=True)


def test_sample_scan_writes_reports(cfg):
    r = scan(cfg)
    assert r.xlsx.exists() and r.docx.exists() and (r.out_dir / "deals.json").exists()
    assert r.counts["APPROVABLE"] == 5 and r.counts["REJECTED"] == 5
    ws = load_workbook(r.xlsx)["All Deals"]
    assert ws.auto_filter.ref and ws.freeze_panes and [c.value for c in ws[1]][:2] == ["approved", "qty"]
    assert "Dolls & Barbie" in load_workbook(r.xlsx).sheetnames


def test_excel_approvals_round_trip_across_sheets(cfg):
    r = scan(cfg)
    wb = load_workbook(r.xlsx)
    ws = wb["Dolls & Barbie"]
    ws["A2"], ws["B2"] = "y", 3
    wb.save(r.xlsx)
    got = read_approvals(r.xlsx)
    assert list(got.values()) == [3]


def test_dry_run_writes_nothing(cfg):
    r = run_scan(cfg, sample=True, dry_run=True)
    assert r.out_dir is None and not cfg.path("output").exists()


def _live_like(monkeypatch, markets=None):
    """Run the real (non-sample) code path with the sample data, so history is used."""
    import shopping_agent as sa
    monkeypatch.setattr(sa, "build_sources", lambda c, s: ([sa.SampleSource(c)], []))
    monkeypatch.setattr(sa, "build_markets", lambda c, s: markets if markets is not None else [sa.SampleMarket(c)])
    monkeypatch.setattr(sa, "RecallChecker", lambda c: sa.SampleRecalls())


def _a_day_passes(cfg):
    import sqlite3
    db = sqlite3.connect(str(cfg.path("data", "history.sqlite")))
    db.execute("UPDATE seen SET last_seen='2020-01-01 00:00:00'")
    db.commit()
    db.close()


def test_history_same_day_rerun_shows_everything_next_day_hides_settled(cfg, monkeypatch):
    _live_like(monkeypatch)
    first = run_scan(cfg, make_reports=False)
    again = run_scan(cfg, make_reports=False)
    assert len(first.deals) == 12 and len(again.deals) == 12 and again.hidden_seen == 0   # same day: nothing hidden
    _a_day_passes(cfg)
    tomorrow = run_scan(cfg, make_reports=False)
    assert tomorrow.hidden_seen == 12 and tomorrow.deals == []


def test_deals_past_the_lookup_limit_stay_eligible(cfg, monkeypatch):
    _live_like(monkeypatch)
    cfg.data["scoring"]["enrich_limit"] = 3
    run_scan(cfg, make_reports=False)
    _a_day_passes(cfg)
    tomorrow = run_scan(cfg, make_reports=False)
    assert tomorrow.hidden_seen == 3 and len(tomorrow.deals) == 9     # only the 3 that got a lookup are settled


def test_failed_lookups_are_retried_next_day(cfg, monkeypatch):
    class Boom:
        name = "boom"

        def lookup(self, deal):
            raise RuntimeError("api down")

    _live_like(monkeypatch, markets=[Boom()])
    run_scan(cfg, make_reports=False)
    _a_day_passes(cfg)
    assert run_scan(cfg, make_reports=False).hidden_seen == 0


def test_rerun_never_overwrites_earlier_workbook_and_approvals_are_found(cfg):
    import shopping_agent as sa
    r1 = run_scan(cfg, sample=True)
    assert sa.active_run(cfg) == r1.out_dir
    wb = load_workbook(r1.xlsx)
    wb["All Deals"]["A2"] = "Y"
    wb.save(r1.xlsx)
    r2 = run_scan(cfg, sample=True)
    assert r2.out_dir != r1.out_dir and r2.out_dir.name.endswith("_r02")
    assert len(read_approvals(r1.xlsx)) == 1                       # earlier approvals untouched
    assert sa.active_run(cfg) == r1.out_dir                         # the run that holds approvals wins
    assert len(sa.run_dirs(cfg)) == 2
    r3 = run_scan(cfg, sample=True)
    assert r3.out_dir.name.endswith("_r03") and sa.active_run(cfg) == r1.out_dir


def test_active_run_is_newest_when_nothing_approved(cfg):
    import shopping_agent as sa
    run_scan(cfg, sample=True)
    r2 = run_scan(cfg, sample=True)
    assert sa.active_run(cfg) == r2.out_dir


def test_video_limit_applies_after_approvals(cfg):
    import shopping_agent as sa
    r = scan(cfg)
    approvable = [d for d in sa.load_deals(r.out_dir / "deals.json") if d.status == "APPROVABLE"]
    last = approvable[-1]                                           # the lowest-ranked opportunity
    wb = load_workbook(r.xlsx)
    ws = wb["All Deals"]
    id_col = [c.value for c in ws[1]].index("deal_id") + 1
    for row in range(2, ws.max_row + 1):
        if ws.cell(row, id_col).value == last.deal_id:
            ws.cell(row, 1).value = "Y"
    wb.save(r.xlsx)
    assert [d.deal_id for d in sa.select_deals(cfg, r.out_dir, limit=2)] == [last.deal_id]
    assert any(last.deal_id in f.name for f in generate_video_plans(cfg, r.out_dir).glob("*.md"))
    assert len(sa.select_deals(cfg, r.out_dir, top_n=3)) == 3        # explicit --top still means "best N"


def test_promo_and_video_outputs(cfg):
    r = scan(cfg)
    out = generate_promo(cfg, r.out_dir)
    for name in ("social_captions.csv", "ad_copy.csv", "website_copy.md", "google_shopping_feed.tsv", "content_calendar.csv"):
        assert (out / name).exists()
    cal = list(csv.DictReader((out / "content_calendar.csv").open(encoding="utf-8")))
    assert len(cal) == 90 and {c["platform"] for c in cal} == {"facebook", "instagram", "tiktok", "snapchat", "threads", "whatsapp", "youtube"}
    for ad in csv.DictReader((out / "ad_copy.csv").open(encoding="utf-8")):
        assert len(ad["headline (30)"]) <= 30 and len(ad["description (90)"]) <= 90
    for row in csv.DictReader((out / "social_captions.csv").open(encoding="utf-8")):
        if row["platform"] == "snapchat":
            assert len(row["caption"]) <= 80
    vids = generate_video_plans(cfg, r.out_dir)
    assert len(list(vids.glob("*.md"))) == 5


class FakeResp:
    def __init__(self, data): self._d = data
    def json(self): return self._d


def fake_shopify(calls, barcode_new_api=True):
    def fake(method, url, json=None, **kw):
        q = json["query"]
        calls.append(q.split("(")[0].split("{")[0].strip() + ":" + q[:40].replace("\n", " "))
        if "locations(" in q:
            return FakeResp({"data": {"locations": {"nodes": [{"id": "gid://shopify/Location/1", "name": "Shop", "isActive": True}]}}})
        if "productVariants" in q:
            return FakeResp({"data": {"productVariants": {"nodes": []}}})
        if "collections(" in q:
            return FakeResp({"data": {"collections": {"nodes": []}}})
        if "collectionCreate" in q:
            return FakeResp({"data": {"collectionCreate": {"collection": {"id": "gid://shopify/Collection/9"}, "userErrors": []}}})
        if "productSet" in q:
            variant = json["variables"]["input"]["variants"][0]
            if "barcodes" in variant and not barcode_new_api:
                return FakeResp({"errors": [{"message": "InputObject 'ProductVariantSetInput' doesn't accept argument 'barcodes'"}]})
            return FakeResp({"data": {"productSet": {"product": {"id": "gid://shopify/Product/42", "handle": "barbie", "title": "Barbie", "status": "DRAFT"}, "userErrors": []}}})
        raise AssertionError(q)
    return fake


def test_shopify_payload_is_draft_with_expected_fields(cfg):
    r = scan(cfg)
    deals = {d["title"]: Deal.from_dict(d) for d in json.loads((r.out_dir / "deals.json").read_text())}
    p = shopify.build_product_input(deals["Barbie Dreamhouse Playset with Pool"], 2, cfg, "gid://shopify/Location/1", "gid://shopify/Collection/9")
    v = p["variants"][0]
    assert p["status"] == "DRAFT" and "files" not in p and p["collections"] == ["gid://shopify/Collection/9"]
    assert v["price"] == "102.99" and v["sku"] == "887961000012" and v["inventoryQuantities"][0]["quantity"] == 2
    assert v["barcodes"] == [{"type": "UPC", "value": "887961000012"}] and "compareAtPrice" not in v
    assert v["inventoryItem"]["cost"] == "49.00" and p["productOptions"][0]["name"] == "Title"
    coat = shopify.build_product_input(deals["Womens Hooded Puffer Winter Coat"], 1, cfg, "L", None)
    assert [x["optionValues"][0]["name"] for x in coat["variants"]] == ["S", "M", "L"]
    assert all("barcodes" not in x and "barcode" not in x for x in coat["variants"])  # no UPC on this one
    assert len({x["sku"] for x in coat["variants"]}) == 3


def test_upload_creates_drafts_logs_and_skips_duplicates(cfg, monkeypatch):
    r = scan(cfg)
    deals = {d["title"]: Deal.from_dict(d) for d in json.loads((r.out_dir / "deals.json").read_text())}
    calls = []
    monkeypatch.setattr(shopify, "request", fake_shopify(calls))
    monkeypatch.setattr(shopify, "sleep", lambda s: None)
    monkeypatch.setenv("SHOPIFY_STORE_DOMAIN", "demo.myshopify.com")
    monkeypatch.setenv("SHOPIFY_ADMIN_TOKEN", "shpat_x")
    chosen = [(deals["Barbie Dreamhouse Playset with Pool"], 2), (deals["Recalled Baby Rocker Seat"], 1)]
    stats = shopify.upload_deals(shopify.ShopifyClient(cfg), cfg, chosen, r.out_dir)
    assert stats == {"created": 1, "skipped": 1, "failed": 0}   # recalled item blocked
    log = list(csv.DictReader(cfg.path("output", "uploaded_log.csv").open(encoding="utf-8")))
    assert log[0]["product_id"] == "gid://shopify/Product/42" and log[0]["needs_own_photos"] == "Y"
    again = shopify.upload_deals(shopify.ShopifyClient(cfg), cfg, chosen[:1], r.out_dir)
    assert again["skipped"] == 1 and again["created"] == 0       # already in uploaded_log
    out = generate_promo(cfg, r.out_dir)                          # feed now includes the uploaded product
    assert len(list(csv.reader((out / "google_shopping_feed.tsv").open(encoding="utf-8"), delimiter="\t"))) == 2


def test_upload_falls_back_to_old_barcode_field(cfg, monkeypatch):
    r = scan(cfg)
    deal = next(Deal.from_dict(d) for d in json.loads((r.out_dir / "deals.json").read_text()) if d["title"].startswith("Barbie"))
    monkeypatch.setattr(shopify, "request", fake_shopify([], barcode_new_api=False))
    monkeypatch.setattr(shopify, "sleep", lambda s: None)
    monkeypatch.setenv("SHOPIFY_STORE_DOMAIN", "demo.myshopify.com")
    monkeypatch.setenv("SHOPIFY_ADMIN_TOKEN", "x")
    client = shopify.ShopifyClient(cfg)
    assert shopify.upload_deals(client, cfg, [(deal, 1)], r.out_dir)["created"] == 1 and client.barcode_field == "barcode"


def test_dry_run_upload_calls_nothing(cfg, monkeypatch):
    r = scan(cfg)
    deal = Deal.from_dict(json.loads((r.out_dir / "deals.json").read_text())[0])
    monkeypatch.setattr(shopify, "request", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network call")))
    assert shopify.upload_deals(shopify.ShopifyClient(cfg, dry_run=True), cfg, [(deal, 1)], r.out_dir)["failed"] == 0


def test_client_requires_credentials(cfg, monkeypatch):
    monkeypatch.delenv("SHOPIFY_ADMIN_TOKEN", raising=False)
    try:
        shopify.ShopifyClient(cfg)
        assert False
    except shopify.ShopifyError as e:
        assert ".env" in str(e)


def test_client_credentials_token_fetched_cached_and_used(cfg, monkeypatch):
    monkeypatch.delenv("SHOPIFY_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("SHOPIFY_STORE_DOMAIN", "demo-store")          # short form is expanded
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "cid")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "sec")
    seen = []

    def fake(method, url, json=None, data=None, headers=None, **kw):
        seen.append((url, data, headers))
        if url.endswith("/admin/oauth/access_token"):
            return FakeResp({"access_token": f"tok{len(seen)}", "expires_in": 86399})
        return FakeResp({"data": {"shop": {"name": "Demo"}}})

    monkeypatch.setattr(shopify, "request", fake)
    c = shopify.ShopifyClient(cfg)
    assert c.domain == "demo-store.myshopify.com"
    c.gql("query { shop { name } }")
    c.gql("query { shop { name } }")
    token_calls = [s for s in seen if s[0].endswith("/admin/oauth/access_token")]
    assert len(token_calls) == 1 and token_calls[0][1] == {"grant_type": "client_credentials", "client_id": "cid", "client_secret": "sec"}
    assert seen[1][2]["X-Shopify-Access-Token"] == "tok1"
    c._expires = 0                                                    # simulate the 24h expiry
    c.gql("query { shop { name } }")
    assert len([s for s in seen if s[0].endswith("/admin/oauth/access_token")]) == 2


def test_static_admin_token_still_works(cfg, monkeypatch):
    monkeypatch.setenv("SHOPIFY_STORE_DOMAIN", "demo.myshopify.com")
    monkeypatch.setenv("SHOPIFY_ADMIN_TOKEN", "shpat_abc")
    assert shopify.ShopifyClient(cfg).access_token() == "shpat_abc"


def test_shop_not_permitted_gives_a_useful_hint(cfg, monkeypatch):
    monkeypatch.delenv("SHOPIFY_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("SHOPIFY_STORE_DOMAIN", "demo.myshopify.com")
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "cid")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "sec")

    def boom(*a, **k):
        raise shopify.HTTPFailure("400 from demo: Oauth error shop_not_permitted")

    monkeypatch.setattr(shopify, "request", boom)
    try:
        shopify.ShopifyClient(cfg).access_token()
        assert False
    except shopify.ShopifyError as e:
        assert "same Shopify organization" in str(e)


def test_check_command_reports_ok(cfg, monkeypatch, capsys):
    monkeypatch.setenv("BESTBUY_API_KEY", "k")
    monkeypatch.setenv("SHOPIFY_STORE_DOMAIN", "demo.myshopify.com")
    monkeypatch.setenv("SHOPIFY_ADMIN_TOKEN", "shpat_abc")
    monkeypatch.setattr(shopify, "get_json", lambda url, **k: {"products": [{"name": "TV", "salePrice": 99}]})
    monkeypatch.setattr(shopify.ShopifyClient, "gql", lambda self, q, v=None: {
        "shop": {"name": "Demo", "myshopifyDomain": "demo.myshopify.com"},
        "locations": {"nodes": [{"name": "Shop", "isActive": True}]},
        "currentAppInstallation": {"accessScopes": [{"handle": h} for h in ("write_products", "read_products", "write_inventory")]}})
    shopify.cmd_check(cfg, None)
    out = capsys.readouterr().out
    assert "key works" in out and "connected to 'Demo'" in out and "All good." in out and "FAIL" not in out
    monkeypatch.setattr(shopify.ShopifyClient, "gql", lambda self, q, v=None: {
        "shop": {"name": "Demo", "myshopifyDomain": "d"}, "locations": {"nodes": []},
        "currentAppInstallation": {"accessScopes": [{"handle": "read_products"}]}})
    shopify.cmd_check(cfg, None)
    assert "missing access scopes: write_inventory, write_products" in capsys.readouterr().out
