#!/usr/bin/env python3
"""Automatic store-posted price checking for MapleAisle Canada.

For each product, this module fetches the product's direct product page at
the store (``priceUrl`` when present, otherwise the first store URL that
points at a single product rather than a search/category listing) and parses
the price the store currently posts there. Search and category URLs are
never scraped for a price: they list many products, so any number found
there would be ambiguous.

Parsing order per page:
  1. IKEA Canada product pages: the embedded ``"price":["NN.NN"]`` analytics
     value (verified against live ikea.com/ca pages).
  2. JSON-LD ``Product`` offers (``"offers": {"price": ...}``).
  3. Open Graph / product meta tags (``product:price:amount``).
  4. Generic embedded JSON ``"price": NN.NN`` values, accepted only when the
     candidate is plausible against the product's last verified price.

A candidate price is accepted only if it is a sane CAD amount and within
0.2x-5x of the last verified price (guards against picking up a shipping
fee, an accessory, or a different variant). If nothing plausible is found,
the caller keeps the last verified price — a price is never fabricated.

Known limits (verified Dec 28, 2026): Walmart.ca, Costco.ca, Best Buy CA,
Canadian Tire and Home Depot CA answer plain HTTP clients with 403s,
timeouts or bot walls, and Amazon.ca returns a stripped interstitial.
Those checks are recorded as failed and the last verified price is kept.
IKEA Canada product pages are fully readable and are the reliable
automatic source today.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import requests

logger = logging.getLogger("mapleaisle.price_check")

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-CA,en;q=0.9",
}
REQUEST_TIMEOUT = 20

# URL fragments that mark a single-product page (safe to parse a price from)
PRODUCT_URL_MARKERS = ("/p/", "/ip/", "/products/", "/product/", "-p-", "/pdp/")
# URL fragments that mark a listing page (never parse a price from these)
LISTING_URL_MARKERS = (
    "/s?", "search", "/cat/", "/category", "catalogsearch", "/browse/",
    "keyword=", "?q=", "search-results",
)


def is_product_url(url: str) -> bool:
    low = url.lower()
    if any(m in low for m in LISTING_URL_MARKERS):
        return False
    return any(m in low for m in PRODUCT_URL_MARKERS)


def candidate_urls(product: dict[str, Any]) -> list[str]:
    """Direct product-page URLs to check, best first, de-duplicated."""
    urls: list[str] = []
    price_url = str(product.get("priceUrl") or "").strip()
    if price_url:
        urls.append(price_url)
    for store in product.get("stores", []):
        url = str(store.get("url") or store.get("base_url") or "").strip()
        if url and is_product_url(url):
            urls.append(url)
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _plausible(value: float, reference: float) -> bool:
    if not (0.50 <= value <= 5000.00):
        return False
    if reference and reference > 0:
        return reference * 0.2 <= value <= reference * 5
    return True


def parse_price_from_html(html_text: str, reference_price: float) -> float | None:
    """Extract the store-posted CAD price from a product page, or None."""
    # 1. IKEA embedded analytics price
    for m in re.finditer(r'"price":\s*\[\s*"([0-9]{1,5}\.[0-9]{2})"\s*\]', html_text):
        value = float(m.group(1))
        if _plausible(value, reference_price):
            return value
    # 2. JSON-LD offers price
    for m in re.finditer(
        r'"offers"\s*:\s*\{[^}]*?"price"\s*:\s*"?([0-9]{1,5}\.[0-9]{2})"?', html_text, re.S
    ):
        value = float(m.group(1))
        if _plausible(value, reference_price):
            return value
    # 3. product:price:amount meta tag
    m = re.search(
        r'property=["\']product:price:amount["\']\s+content=["\']([0-9]{1,5}\.[0-9]{2})["\']',
        html_text,
    )
    if m and _plausible(float(m.group(1)), reference_price):
        return float(m.group(1))
    # 4. Generic embedded JSON prices — take the most frequent plausible one
    counts: dict[float, int] = {}
    for m in re.finditer(r'"price"\s*:\s*"?([0-9]{1,5}\.[0-9]{2})"?', html_text):
        value = float(m.group(1))
        if _plausible(value, reference_price):
            counts[value] = counts.get(value, 0) + 1
    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0]
    return None


def check_product_price(
    product: dict[str, Any], session: requests.Session | None = None
) -> dict[str, Any]:
    """Check one product's store-posted price.

    Returns a dict: {status: "verified"|"failed"|"no_product_url",
    price: float|None, source: url|None, detail: str}.
    """
    urls = candidate_urls(product)
    if not urls:
        return {
            "status": "no_product_url",
            "price": None,
            "source": None,
            "detail": "No direct product-page URL; stores are search/listing links only.",
        }
    reference = float(product.get("price") or 0)
    sess = session or requests.Session()
    errors: list[str] = []
    for url in urls:
        try:
            resp = sess.get(url, headers=BROWSER_HEADERS, timeout=REQUEST_TIMEOUT)
            if resp.status_code != 200:
                errors.append(f"{url} -> HTTP {resp.status_code}")
                continue
            price = parse_price_from_html(resp.text, reference)
            if price is not None:
                return {"status": "verified", "price": price, "source": url, "detail": "ok"}
            errors.append(f"{url} -> 200 but no plausible price parsed")
        except Exception as exc:  # network, timeout, TLS — recorded, never fatal
            errors.append(f"{url} -> {type(exc).__name__}: {exc}")
    return {
        "status": "failed",
        "price": None,
        "source": urls[0],
        "detail": "; ".join(errors)[:400],
    }
