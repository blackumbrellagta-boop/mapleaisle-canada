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

Boxing Week label detection (added Dec 30, 2026): while a product page's
HTML is in hand, it is also tested for the store's own Boxing Week / Boxing
Day label (``BOXING_WEEK_RE``). The result rides along with the price
result as ``boxingWeek`` (True/False) plus ``boxingWeekChecked`` (True when
at least one candidate page was actually read). A page counts as read only
when the fetch returned HTTP 200 with a non-trivial body — bot-wall block
pages are tiny and never count, so a blocked fetch can never clear a flag.
The caller (fetch_trends.py) persists the flag onto the product record and
clears it only on a checked page with no label; an unchecked product keeps
its last flag state, exactly like prices.

Known limits (verified Dec 28, 2026): Walmart.ca, Costco.ca, Best Buy CA,
Canadian Tire and Home Depot CA answer plain HTTP clients with 403s,
timeouts or bot walls, and Amazon.ca returns a stripped interstitial.
Those checks are recorded as failed and the last verified price is kept.
IKEA Canada product pages are fully readable and are the reliable
automatic source today.

Price history (added Dec 28, 2026): each product in data/products.json
carries a ``priceHistory`` array of {"date", "price"} points — one point
per day, recorded ONLY on days the price was actually verified at the
store (never back-filled, never invented). The history lives inside
products.json rather than a separate file because two independent
writers (this pipeline on GitHub Actions and the Vultr scanner) already
read, rewrite and commit products.json on their own schedules; a side
file would need both commit paths changed and could silently fall out
of sync. Derived fields (lowestPrice30d, previousPrice, priceDrop,
atLowest30d, priceHistoryDays) are recomputed from the recorded points
on every run by ``update_price_history`` below.
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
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

# The store's own Boxing Week / Boxing Day label, searched in the raw HTML
# of a product page we already downloaded for the price check.
BOXING_WEEK_RE = re.compile(r"boxing\s*(week|day)", re.I)
# A fetched page shorter than this is a block/interstitial page, not a real
# product page — it is never treated as a label check (see module docstring).
MIN_LABEL_CHECK_BYTES = 2000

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


def has_boxing_week_label(html_text: str) -> bool:
    """True when the page HTML carries the store's own Boxing Week label."""
    return bool(BOXING_WEEK_RE.search(html_text))


def check_product_price(
    product: dict[str, Any], session: requests.Session | None = None
) -> dict[str, Any]:
    """Check one product's store-posted price.

    Returns a dict: {status: "verified"|"failed"|"no_product_url",
    price: float|None, source: url|None, detail: str,
    boxingWeek: bool|None, boxingWeekChecked: bool}.

    ``boxingWeek`` is True/False when at least one candidate page was
    actually read (HTTP 200, non-trivial body); it is None — and
    ``boxingWeekChecked`` False — when no page could be read, so the
    caller keeps the product's last flag state.
    """
    urls = candidate_urls(product)
    if not urls:
        return {
            "status": "no_product_url",
            "price": None,
            "source": None,
            "detail": "No direct product-page URL; stores are search/listing links only.",
            "boxingWeek": None,
            "boxingWeekChecked": False,
        }
    reference = float(product.get("price") or 0)
    sess = session or requests.Session()
    errors: list[str] = []
    boxing_checked = False
    boxing_seen = False
    for url in urls:
        try:
            resp = sess.get(url, headers=BROWSER_HEADERS, timeout=REQUEST_TIMEOUT)
            if resp.status_code != 200:
                errors.append(f"{url} -> HTTP {resp.status_code}")
                continue
            if len(resp.text) >= MIN_LABEL_CHECK_BYTES:
                boxing_checked = True
                if has_boxing_week_label(resp.text):
                    boxing_seen = True
            price = parse_price_from_html(resp.text, reference)
            if price is not None:
                return {
                    "status": "verified",
                    "price": price,
                    "source": url,
                    "detail": "ok",
                    "boxingWeek": boxing_seen if boxing_checked else None,
                    "boxingWeekChecked": boxing_checked,
                }
            errors.append(f"{url} -> 200 but no plausible price parsed")
        except Exception as exc:  # network, timeout, TLS — recorded, never fatal
            errors.append(f"{url} -> {type(exc).__name__}: {exc}")
    return {
        "status": "failed",
        "price": None,
        "source": urls[0],
        "detail": "; ".join(errors)[:400],
        "boxingWeek": boxing_seen if boxing_checked else None,
        "boxingWeekChecked": boxing_checked,
    }


# ---------------------------------------------------------------------------
# Price history — recorded points only; nothing is ever back-filled.
# ---------------------------------------------------------------------------

HISTORY_WINDOW_DAYS = 30      # "lowest in 30 days" window
HISTORY_RETENTION_DAYS = 120  # points older than this are pruned


def _parse_iso_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _clean_history(raw: Any) -> list[dict[str, Any]]:
    """Validate/sort a raw priceHistory value into [{date, price}] points."""
    points: dict[str, float] = {}
    if isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            day = _parse_iso_date(entry.get("date"))
            try:
                price = round(float(entry.get("price")), 2)
            except (TypeError, ValueError):
                continue
            if day is not None and price > 0:
                points[day.isoformat()] = price
    return [{"date": d, "price": points[d]} for d in sorted(points)]


def record_price_point(
    history: list[dict[str, Any]], date_iso: str, price: float
) -> list[dict[str, Any]]:
    """Record one verified price for a day (replaces any same-day point).

    Points older than HISTORY_RETENTION_DAYS relative to ``date_iso`` are
    pruned so products.json stays bounded.
    """
    day = _parse_iso_date(date_iso)
    if day is None:
        return _clean_history(history)
    points = {p["date"]: p["price"] for p in _clean_history(history)}
    points[day.isoformat()] = round(float(price), 2)
    cutoff = (day - timedelta(days=HISTORY_RETENTION_DAYS)).isoformat()
    return [
        {"date": d, "price": points[d]} for d in sorted(points) if d >= cutoff
    ]


def price_history_fields(
    history: list[dict[str, Any]], current_price: float, today_iso: str
) -> dict[str, Any]:
    """Derive the display fields from recorded points only.

    - lowestPrice30d / lowestPrice30dDate: cheapest recorded point inside
      the last HISTORY_WINDOW_DAYS days (today included).
    - previousPrice: the most recent recorded point BEFORE today.
    - priceDrop: current price is below previousPrice.
    - atLowest30d: an earlier point exists inside the window and the
      current price matches or beats every earlier point in the window
      (i.e. today set a new 30-day low). False while today is the only
      recorded day — a one-day-old history cannot claim a 30-day low.
    - priceHistoryDays: number of distinct recorded days.
    """
    points = _clean_history(history)
    today = _parse_iso_date(today_iso) or date.today()
    window_start = (today - timedelta(days=HISTORY_WINDOW_DAYS - 1)).isoformat()
    current = round(float(current_price), 2)

    window = [p for p in points if window_start <= p["date"] <= today.isoformat()]
    earlier = [p for p in points if p["date"] < today.isoformat()]
    earlier_window = [p for p in window if p["date"] < today.isoformat()]

    lowest = min(window, key=lambda p: p["price"]) if window else None
    previous_price = earlier[-1]["price"] if earlier else None
    return {
        "lowestPrice30d": lowest["price"] if lowest else None,
        "lowestPrice30dDate": lowest["date"] if lowest else None,
        "previousPrice": previous_price,
        "priceDrop": bool(
            previous_price is not None and current < previous_price - 0.001
        ),
        "atLowest30d": bool(
            earlier_window
            and current <= min(p["price"] for p in earlier_window) + 0.001
        ),
        "priceHistoryDays": len(points),
    }


def update_price_history(
    product: dict[str, Any], today_iso: str, *, verified: bool
) -> dict[str, Any]:
    """Maintain a product's priceHistory + derived fields in place.

    - A product with no history yet is seeded with a single point: today's
      date at its current price (by this tracker's invariant the current
      price is the last verified price, so the seed is a real recorded
      price, first charted today — not a back-dated claim).
    - When ``verified`` is True, today's point is (re)recorded at the
      product's current price, which the caller has just pulled from the
      store. When False, no new point is added: the price was not observed
      today, so claiming it for today would fabricate history.
    - Derived fields are recomputed either way.
    """
    current = round(float(product.get("price") or 0), 2)
    history = _clean_history(product.get("priceHistory"))
    if not history and current > 0:
        history = record_price_point(history, today_iso, current)
    elif verified and current > 0:
        history = record_price_point(history, today_iso, current)
    product["priceHistory"] = history
    product.update(price_history_fields(history, current, today_iso))
    return product
