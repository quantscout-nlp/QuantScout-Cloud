"""Walmart Affiliate (Impact) Product API: requests are RSA-signed.
Docs: https://walmart.io/docs/affiliates/v1/search"""
from __future__ import annotations

import base64
import time
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from ..http import get_json
from ..models import Deal
from .base import Source, to_float

ENDPOINT = "https://developer.api.walmart.com/api-proxy/service/affil/product/v2/search"


def sign_headers(consumer_id: str, key_version: str, private_key_pem: bytes, timestamp_ms: int | None = None) -> dict:
    ts = str(timestamp_ms or int(time.time() * 1000))
    to_sign = {"WM_CONSUMER.ID": consumer_id, "WM_CONSUMER.INTIMESTAMP": ts, "WM_SEC.KEY_VERSION": key_version}
    canonical = "".join(f"{to_sign[k]}\n" for k in sorted(to_sign))
    key = serialization.load_pem_private_key(private_key_pem, password=None)
    sig = key.sign(canonical.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return {**to_sign, "WM_SEC.AUTH_SIGNATURE": base64.b64encode(sig).decode()}


class WalmartSource(Source):
    name = "walmart"
    required_env = ("WALMART_CONSUMER_ID", "WALMART_PRIVATE_KEY_PATH")

    def available(self):
        return super().available() and Path(self.cfg.path(self.cfg.env("WALMART_PRIVATE_KEY_PATH"))).exists()

    def search(self, query, category, limit):
        pem = Path(self.cfg.path(self.cfg.env("WALMART_PRIVATE_KEY_PATH"))).read_bytes()
        headers = sign_headers(self.cfg.env("WALMART_CONSUMER_ID"), self.cfg.env("WALMART_KEY_VERSION") or "1", pem)
        headers["Accept"] = "application/json"
        data = get_json(ENDPOINT, headers=headers, params={"query": query, "numItems": min(limit, 25)}, min_interval=0.5)
        return [d for d in (self._parse(i, category) for i in data.get("items", [])) if d]

    @staticmethod
    def _parse(i: dict, category: str) -> Deal | None:
        price, msrp = to_float(i.get("salePrice")), to_float(i.get("msrp"))
        if not price or not i.get("name"):
            return None
        if msrp and msrp <= price:  # not on sale
            return None
        return Deal(source="walmart", retailer="Walmart", title=i["name"], price=price, list_price=msrp,
                    brand=i.get("brandName") or "", category=category, upc=str(i.get("upc") or ""),
                    image_url=i.get("largeImage") or i.get("mediumImage") or "",
                    url=i.get("productTrackingUrl") or i.get("productUrl") or "",
                    in_stock=str(i.get("stock", "Available")).lower().startswith("avail"))
