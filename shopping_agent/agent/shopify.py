"""Create DRAFT products in Shopify through the Admin GraphQL API (productSet)."""
from __future__ import annotations

import csv
import logging
import time
from datetime import datetime
from pathlib import Path

from . import listing
from .http import request
from .models import Deal
from .scoring import compare_at_price

log = logging.getLogger("agent.shopify")
sleep = time.sleep

PRODUCT_SET = """mutation($input: ProductSetInput!) {
  productSet(input: $input, synchronous: true) {
    product { id handle title status }
    userErrors { field message }
  }
}"""
FIND_VARIANT = """query($q: String!) {
  productVariants(first: 1, query: $q) { nodes { id sku barcode product { id title handle } } }
}"""
FIND_COLLECTION = 'query($q: String!) { collections(first: 1, query: $q) { nodes { id title } } }'
CREATE_COLLECTION = """mutation($input: CollectionInput!) {
  collectionCreate(input: $input) { collection { id } userErrors { field message } }
}"""
LOCATIONS = "query { locations(first: 20) { nodes { id name isActive } } }"
LOG_COLUMNS = ["uploaded_at", "deal_id", "product_id", "handle", "title", "sell_price", "buy_price", "qty",
                "barcode", "needs_own_photos", "admin_url"]


class ShopifyError(Exception):
    pass


class ShopifyClient:
    def __init__(self, cfg, dry_run: bool = False):
        self.cfg, self.dry_run = cfg, dry_run
        self.domain = cfg.env("SHOPIFY_STORE_DOMAIN").replace("https://", "").strip("/")
        self.token = cfg.env("SHOPIFY_ADMIN_TOKEN")
        self.version = cfg.get("shopify", "api_version", default="2026-10")
        self.barcode_field = "barcodes"
        self._location = None
        self._collections: dict[str, str] = {}
        if not dry_run and not (self.domain and self.token):
            raise ShopifyError("Set SHOPIFY_STORE_DOMAIN and SHOPIFY_ADMIN_TOKEN in .env (see .env.example).")

    # --- transport -------------------------------------------------------
    def gql(self, query: str, variables: dict | None = None) -> dict:
        url = f"https://{self.domain}/admin/api/{self.version}/graphql.json"
        for attempt in range(5):
            body = request("POST", url, json={"query": query, "variables": variables or {}},
                           headers={"X-Shopify-Access-Token": self.token, "Content-Type": "application/json"},
                           min_interval=0.3).json()
            errors = body.get("errors") or []
            if any((e.get("extensions") or {}).get("code") == "THROTTLED" for e in errors if isinstance(e, dict)):
                sleep(2 * (attempt + 1))
                continue
            if errors:
                raise ShopifyError("; ".join(e.get("message", str(e)) if isinstance(e, dict) else str(e) for e in errors))
            return body["data"]
        raise ShopifyError("Shopify kept throttling the request")

    # --- lookups ---------------------------------------------------------
    def location_id(self) -> str:
        if self.dry_run:
            return "gid://shopify/Location/DRYRUN"
        if not self._location:
            nodes = [n for n in self.gql(LOCATIONS)["locations"]["nodes"] if n.get("isActive")]
            wanted = self.cfg.get("shopify", "location_name", default="")
            pick = next((n for n in nodes if wanted and n["name"].lower() == wanted.lower()), nodes[0] if nodes else None)
            if not pick:
                raise ShopifyError("No active inventory location found (needs read_locations scope).")
            self._location = pick["id"]
        return self._location

    def find_existing(self, sku: str, barcode: str) -> dict | None:
        if self.dry_run:
            return None
        for q in ([f"barcode:{barcode}"] if barcode else []) + [f"sku:{sku}"]:
            nodes = self.gql(FIND_VARIANT, {"q": q})["productVariants"]["nodes"]
            if nodes:
                return nodes[0]
        return None

    def collection_id(self, title: str) -> str | None:
        if not title:
            return None
        if self.dry_run:
            return "gid://shopify/Collection/DRYRUN"
        if title not in self._collections:
            safe = title.replace('"', "")
            nodes = self.gql(FIND_COLLECTION, {"q": f'title:"{safe}"'})["collections"]["nodes"]
            exact = [n for n in nodes if n["title"].lower() == title.lower()]
            if exact:
                self._collections[title] = exact[0]["id"]
            else:
                res = self.gql(CREATE_COLLECTION, {"input": {"title": title}})["collectionCreate"]
                if res["userErrors"]:
                    raise ShopifyError(f"collection '{title}': {res['userErrors']}")
                self._collections[title] = res["collection"]["id"]
        return self._collections[title]

    def product_set(self, payload: dict) -> dict:
        res = self.gql(PRODUCT_SET, {"input": payload})["productSet"]
        if res["userErrors"]:
            raise ShopifyError("; ".join(f"{e['field']}: {e['message']}" for e in res["userErrors"]))
        return res["product"]


def barcode_type(code: str) -> str:
    return {12: "UPC", 13: "EAN"}.get(len(code), "GTIN")


def build_product_input(deal: Deal, qty: int, cfg, location_id: str, collection_id: str | None,
                        barcode_field: str = "barcodes") -> dict:
    kind = cfg.kind_of(deal.category)
    sizes = listing.size_list(deal)
    names = sizes or ["Default Title"]
    opt = "Size" if sizes else "Title"
    weight = float(cfg.get("shopify", "default_weight_oz", kind, default=16))
    compare = compare_at_price(deal, cfg)
    digits = "".join(c for c in deal.upc if c.isdigit())
    base_sku = listing.sku(deal)
    variants = []
    for name in names:
        v = {
            "optionValues": [{"optionName": opt, "name": name}],
            "price": f"{deal.sell_price:.2f}",
            "sku": base_sku if len(names) == 1 else f"{base_sku}-{listing.slug(name)}",
            "inventoryPolicy": "DENY",
            "inventoryItem": {"tracked": True, "cost": f"{deal.price:.2f}",
                              "measurement": {"weight": {"value": weight, "unit": "OUNCES"}}},
            "inventoryQuantities": [{"locationId": location_id, "name": "available", "quantity": qty}],
        }
        if compare:
            v["compareAtPrice"] = f"{compare:.2f}"
        if len(names) == 1 and 8 <= len(digits) <= 14:  # one barcode can't be shared by several size variants
            v[barcode_field] = [{"type": barcode_type(digits), "value": digits}] if barcode_field == "barcodes" else digits
        variants.append(v)
    payload = {
        "title": listing.clean_title(deal),
        "descriptionHtml": listing.description_html(deal, cfg),
        "vendor": deal.brand or cfg.get("store", "name", default=""),
        "productType": cfg.label_of(deal.category),
        "tags": listing.tags(deal, cfg),
        "status": "DRAFT",  # always. You publish by hand after checking photos and price.
        "seo": listing.seo(deal, cfg),
        "productOptions": [{"name": opt, "values": [{"name": n} for n in names]}],
        "variants": variants,
    }
    if collection_id:
        payload["collections"] = [collection_id]
    if cfg.get("shopify", "upload_retailer_images", default=False) and deal.image_url:
        payload["files"] = [{"originalSource": deal.image_url, "contentType": "IMAGE", "alt": listing.clean_title(deal, 120)}]
    return payload


def _logged_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    with path.open(newline="", encoding="utf-8") as f:
        return {r["deal_id"] for r in csv.DictReader(f)}


def _append_log(path: Path, row: dict) -> None:
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLUMNS)
        if new:
            w.writeheader()
        w.writerow(row)


def upload_deals(client: ShopifyClient, cfg, chosen: list[tuple[Deal, int]], run_dir: Path, force: bool = False) -> dict:
    log_path = cfg.path("output", "uploaded_log.csv")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    done, stats = _logged_ids(log_path), {"created": 0, "skipped": 0, "failed": 0}
    store_handle = client.domain.replace(".myshopify.com", "")
    own_photos = not cfg.get("shopify", "upload_retailer_images", default=False)
    photo_todo = []
    for deal, qty in chosen:
        name = deal.title[:50]
        if deal.status == "REJECTED" and not force:
            print(f"  SKIP  {name}: rejected ({'; '.join(deal.reasons)[:60]}). Use --force to override.")
            stats["skipped"] += 1
            continue
        if deal.deal_id in done:
            print(f"  SKIP  {name}: already uploaded (see output/uploaded_log.csv)")
            stats["skipped"] += 1
            continue
        try:
            existing = client.find_existing(listing.sku(deal), "".join(c for c in deal.upc if c.isdigit()))
            if existing:
                print(f"  SKIP  {name}: already in store as '{existing['product']['title']}'")
                stats["skipped"] += 1
                continue
            coll = client.collection_id(cfg.get("categories", deal.category, "shopify_collection", default=""))
            for attempt in (1, 2):
                payload = build_product_input(deal, qty, cfg, client.location_id(), coll, client.barcode_field)
                if client.dry_run:
                    print(f"  DRY   {name}: would create DRAFT '{payload['title']}' at ${deal.sell_price:.2f}, "
                          f"{len(payload['variants'])} variant(s), qty {qty} each")
                    break
                try:
                    product = client.product_set(payload)
                    break
                except ShopifyError as exc:
                    if attempt == 1 and "barcodes" in str(exc) and client.barcode_field == "barcodes":
                        client.barcode_field = "barcode"  # older API version: retry with the old field name
                        continue
                    raise
            if client.dry_run:
                continue
            numeric = product["id"].rsplit("/", 1)[-1]
            admin_url = f"https://admin.shopify.com/store/{store_handle}/products/{numeric}"
            _append_log(log_path, {"uploaded_at": datetime.now().isoformat(timespec="seconds"), "deal_id": deal.deal_id,
                                   "product_id": product["id"], "handle": product["handle"], "title": product["title"],
                                   "sell_price": deal.sell_price, "buy_price": deal.price, "qty": qty,
                                   "barcode": deal.upc, "needs_own_photos": "Y" if own_photos else "N", "admin_url": admin_url})
            if own_photos:
                photo_todo.append((deal.deal_id, product["title"], admin_url))
            print(f"  OK    {name}: draft created -> {admin_url}")
            stats["created"] += 1
            sleep(0.5)
        except Exception as exc:
            log.error("upload failed for %s: %s", name, exc)
            print(f"  FAIL  {name}: {exc}")
            stats["failed"] += 1
    if photo_todo:
        todo = run_dir / "photos_todo.csv"
        with todo.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if todo.stat().st_size == 0:
                w.writerow(["deal_id", "title", "admin_url", "TODO"])
            w.writerows([(*t, "add your own product photos, then publish") for t in photo_todo])
        print(f"\nPhotos still needed for {len(photo_todo)} products: {todo}")
    print(f"\nDone: {stats['created']} drafts created, {stats['skipped']} skipped, {stats['failed']} failed."
          + ("" if client.dry_run else " Nothing is live until you publish in Shopify."))
    return stats
