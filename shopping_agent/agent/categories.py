"""Guess a category key from free text (used for in-store rows and headline leads)."""
from __future__ import annotations

import re

_GENERIC = {"mens", "womens", "kids", "toys", "gifts", "pants", "set", "doll"}


def classify(text: str, categories: dict) -> str:
    haystack = set(re.findall(r"[a-z0-9]+", (text or "").lower().replace("'", "")))
    best, best_score = "", 0
    for key, cat in categories.items():
        score = 0
        for kw in cat.get("keywords", []):
            words = [w for w in re.findall(r"[a-z0-9]+", kw.lower()) if w not in _GENERIC]
            score += sum(1 for w in words if len(w) > 2 and w.rstrip("s") in {h.rstrip("s") for h in haystack})
        if score > best_score:
            best, best_score = key, score
    return best
