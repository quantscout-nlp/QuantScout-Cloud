"""HTTP with retries, exponential backoff, Retry-After support and per-host pacing."""
from __future__ import annotations

import logging
import time
from urllib.parse import urlparse

import requests

log = logging.getLogger("agent.http")
_last_call: dict[str, float] = {}
sleep = time.sleep  # tests replace this


class HTTPFailure(Exception):
    pass


def _retry_after(resp: requests.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    try:
        return float(value) if value else None
    except ValueError:
        return None


def request(method: str, url: str, *, retries: int = 4, backoff: float = 1.5,
            timeout: float = 30, min_interval: float = 0.0, **kwargs) -> requests.Response:
    host = urlparse(url).netloc
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        wait = _last_call.get(host, 0.0) + min_interval - time.monotonic()
        if min_interval and wait > 0:
            sleep(wait)
        try:
            _last_call[host] = time.monotonic()
            resp = requests.request(method, url, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries:
                sleep(backoff * (2 ** attempt))
                continue
            break
        if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            delay = _retry_after(resp) or backoff * (2 ** attempt)
            log.warning("%s returned %s; retrying in %.1fs", host, resp.status_code, delay)
            sleep(min(delay, 60))
            continue
        if resp.status_code >= 400:
            raise HTTPFailure(f"{resp.status_code} from {host}: {resp.text[:200]}")
        return resp
    raise HTTPFailure(f"network error talking to {host}: {last_exc}")


def get_json(url: str, **kwargs):
    return request("GET", url, **kwargs).json()
