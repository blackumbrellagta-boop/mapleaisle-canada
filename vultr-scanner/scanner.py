#!/usr/bin/env python3
"""MapleAisle Canada — standalone Vultr price scanner (stdlib only).

Same price-pulling logic as scripts/price_check.py in the repo, ported to
the Python standard library so it runs on the Vultr server with nothing to
install (any python3 >= 3.9).

What it does:
- Reads data/products.json from a local clone of the mapleaisle-canada repo.
- For every product with a direct product-page URL (priceUrl, or a store
  URL that points at a single product rather than a search/listing page),
  fetches the page and parses the price the store currently posts.
- A pulled price REPLACES the snapshot price automatically (priceDelta
  records the change). A failed pull keeps the last verified price and
  records the attempt. Prices are never invented.
- Boxing Week label detection (added Dec 30, 2026): the product-page HTML
  already downloaded for the price check is also tested for the store's
  own Boxing Week / Boxing Day label, and the flag is persisted onto the
  product (boxingWeek / boxingWeekChecked) with the same rules as
  scripts/price_check.py — cleared only on a page actually read with no
  label; a blocked or failed fetch keeps the last flag state. Active
  entries in data/boxing-week-overrides.json (beside the data file) win
  over the scan result, exactly as in scripts/fetch_trends.py.
- Re-sorts products by the existing trendScore/interestDelta (trend scoring
  itself stays with the daily full refresh in GitHub Actions).
- Writes the file back in place. run_scanner.sh then commits and pushes it
  to GitHub, and GitHub Pages republishes the site.

Usage:
    python3 scanner.py --data /opt/mapleaisle-canada/data/products.json
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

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

# The store's own Boxing Week / Boxing Day label (see module docstring).
BOXING_WEEK_RE = re.compile(r"boxing\s*(week|day)", re.I)
# A fetched page shorter than this is a block/interstitial page, not a real
# product page — it never counts as a label check.
MIN_LABEL_CHECK_BYTES = 2000

PRODUCT_URL_MARKERS = ("/p/", "/ip/", "/products/", "/product/", "-p-", "/pdp/")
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
    for m in re.finditer(r'"price":\s*\[\s*"([0-9]{1,5}\.[0-9]{2})"\s*\]', html_text):
        value = float(m.group(1))
        if _plausible(value, reference_price):
            return value
    for m in re.finditer(
        r'"offers"\s*:\s*\{[^}]*?"price"\s*:\s*"?([0-9]{1,5}\.[0-9]{2})"?', html_text, re.S
    ):
        value = float(m.group(1))
        if _plausible(value, reference_price):
            return value
    m = re.search(
        r'property=["\']product:price:amount["\']\s+content=["\']([0-9]{1,5}\.[0-9]{2})["\']',
        html_text,
    )
    if m and _plausible(float(m.group(1)), reference_price):
        return float(m.group(1))
    counts: dict[float, int] = {}
    for m in re.finditer(r'"price"\s*:\s*"?([0-9]{1,5}\.[0-9]{2})"?', html_text):
        value = float(m.group(1))
        if _plausible(value, reference_price):
            counts[value] = counts.get(value, 0) + 1
    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0]
    return None


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers=BROWSER_HEADERS)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT, context=ctx) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        return resp.read().decode("utf-8", errors="ignore")


def has_boxing_week_label(html_text: str) -> bool:
    """True when the page HTML carries the store's own Boxing Week label."""
    return bool(BOXING_WEEK_RE.search(html_text))


def check_product_price(product: dict[str, Any]) -> dict[str, Any]:
    """Price result plus the Boxing Week label result (see price_check.py).

    boxingWeek is True/False when at least one candidate page was actually
    read; None (with boxingWeekChecked False) when no page could be read,
    so the caller keeps the product's last flag state.
    """
    urls = candidate_urls(product)
    if not urls:
        return {"status": "no_product_url", "price": None, "source": None,
                "detail": "No direct product-page URL.",
                "boxingWeek": None, "boxingWeekChecked": False}
    reference = float(product.get("price") or 0)
    errors: list[str] = []
    boxing_checked = False
    boxing_seen = False
    for url in urls:
        try:
            html_text = fetch(url)
            if len(html_text) >= MIN_LABEL_CHECK_BYTES:
                boxing_checked = True
                if has_boxing_week_label(html_text):
                    boxing_seen = True
            price = parse_price_from_html(html_text, reference)
            if price is not None:
                return {"status": "verified", "price": price, "source": url,
                        "detail": "ok",
                        "boxingWeek": boxing_seen if boxing_checked else None,
                        "boxingWeekChecked": boxing_checked}
            errors.append(f"{url} -> 200 but no plausible price parsed")
        except Exception as exc:
            errors.append(f"{url} -> {type(exc).__name__}: {exc}")
    return {"status": "failed", "price": None, "source": urls[0],
            "detail": "; ".join(errors)[:400],
            "boxingWeek": boxing_seen if boxing_checked else None,
            "boxingWeekChecked": boxing_checked}


# ---------------------------------------------------------------------------
# Boxing Week flag persistence + curated overrides — same semantics as
# scripts/fetch_trends.py in the repo. The scan sets the flag from the
# store's own page label; data/boxing-week-overrides.json covers the cases
# no page scan can see (flyer, banner, TV) and an active override wins.
# An override is active from its optional "starts" date through its "ends"
# date, inclusive. When an override expires, a product it alone was
# flagging loses the flag on the next run; a scan-confirmed flag is kept.
# ---------------------------------------------------------------------------

def load_boxing_week_overrides(overrides_path: Path) -> dict[str, dict[str, Any]]:
    """Load data/boxing-week-overrides.json as {productId: entry}."""
    try:
        raw = json.loads(overrides_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = raw.get("overrides") if isinstance(raw, dict) else raw
    out: dict[str, dict[str, Any]] = {}
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and entry.get("productId"):
                out[str(entry["productId"])] = entry
    return out


def _override_active(entry: dict[str, Any], today_iso: str) -> bool:
    starts = str(entry.get("starts") or "")[:10]
    ends = str(entry.get("ends") or "")[:10]
    if starts and today_iso < starts:
        return False
    if ends and today_iso > ends:
        return False
    return True


def apply_boxing_week_result(
    item: dict[str, Any], result: dict[str, Any], today_iso: str
) -> None:
    """Persist the scan's Boxing Week label result onto a product, in place.

    Only a check that actually read a product page may set or clear the
    flag; anything else keeps the last state (same rule as prices).
    """
    if result.get("boxingWeekChecked"):
        item["boxingWeek"] = bool(result.get("boxingWeek"))
        item["boxingWeekChecked"] = today_iso
        item["boxingWeekSource"] = "scan"
    else:
        item.setdefault("boxingWeek", False)
        item.setdefault("boxingWeekChecked", None)


def apply_boxing_week_overrides(
    products: list[dict[str, Any]],
    overrides: dict[str, dict[str, Any]],
    today_iso: str,
) -> None:
    """Merge the curated override list into the products, in place.

    An active override wins over the scan result. An expired override no
    longer flags a product whose only basis was that override.
    """
    for item in products:
        entry = overrides.get(str(item.get("id") or ""))
        if entry is not None and _override_active(entry, today_iso):
            item["boxingWeek"] = True
            item["boxingWeekSource"] = "override"
            item["boxingWeekOverrideEnds"] = str(entry.get("ends") or "")[:10] or None
        elif item.get("boxingWeekSource") == "override":
            item["boxingWeek"] = False
            item["boxingWeekSource"] = None
            item["boxingWeekOverrideEnds"] = None


# ---------------------------------------------------------------------------
# Price history — identical logic to scripts/price_check.py in the repo
# (ported; stdlib only). Recorded points only; nothing is back-filled.
# Each product's priceHistory lives inside data/products.json, and the
# derived fields (lowestPrice30d, previousPrice, priceDrop, atLowest30d,
# priceHistoryDays) are recomputed on every run.
# ---------------------------------------------------------------------------

HISTORY_WINDOW_DAYS = 30      # "lowest in 30 days" window
HISTORY_RETENTION_DAYS = 120  # points older than this are pruned


def _parse_iso_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _clean_history(raw: Any) -> list[dict[str, Any]]:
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
    """Maintain priceHistory + derived fields in place (see price_check.py).

    Seeds an empty history with today's point at the current (last
    verified) price; records a new point only when this run verified the
    price at the store; recomputes the derived fields either way.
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


def main() -> int:
    parser = argparse.ArgumentParser(description="MapleAisle Vultr price scanner")
    parser.add_argument("--data", required=True, help="Path to data/products.json")
    args = parser.parse_args()

    data_path = Path(args.data)
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    products = payload.get("products")
    if not isinstance(products, list) or not products:
        print("ERROR: products.json has no products; refusing to write.", file=sys.stderr)
        return 1

    now_utc = datetime.now(timezone.utc)
    today_iso = now_utc.strftime("%Y-%m-%d")
    summary = {"attempted": 0, "verified": 0, "changed": 0, "failed": 0, "no_product_url": 0}

    def run_one(product: dict[str, Any]) -> dict[str, Any]:
        item = dict(product)
        result = check_product_price(item)
        old_price = float(item.get("price") or 0)
        item["priceCheckAttempted"] = today_iso
        if result["status"] == "verified" and result["price"] is not None:
            new_price = round(float(result["price"]), 2)
            item["price"] = new_price
            item["priceDelta"] = round(new_price - old_price, 2)
            item["priceChecked"] = today_iso
            item["priceSource"] = result["source"]
            item["priceCheckStatus"] = "verified"
        elif result["status"] == "no_product_url":
            item["priceCheckStatus"] = "no_product_url"
            item.setdefault("priceDelta", 0)
        else:
            item["priceCheckStatus"] = "failed_kept_last_verified"
            item.setdefault("priceDelta", 0)
            print(f"WARN price check failed for {item.get('id')} "
                  f"(keeping {old_price:.2f}): {result['detail']}")
        # Boxing Week label: persist this run's label result (a page that
        # was actually read may set or clear the flag; anything else keeps
        # the last state). Overrides are merged after all products run.
        apply_boxing_week_result(item, result, today_iso)
        # Price history: record today's point only on a verified pull;
        # recompute derived fields either way. Never wipes history.
        update_price_history(
            item, today_iso, verified=(result["status"] == "verified")
        )
        item["_status"] = result["status"]
        return item

    with ThreadPoolExecutor(max_workers=6) as pool:
        updated = list(pool.map(run_one, products))

    # Curated Boxing Week overrides (flyer/banner/TV cases) win over the
    # scan result — same merge as scripts/fetch_trends.py.
    apply_boxing_week_overrides(
        updated,
        load_boxing_week_overrides(data_path.parent / "boxing-week-overrides.json"),
        today_iso,
    )

    for item in updated:
        status = item.pop("_status")
        summary["attempted"] += 1
        if status == "verified":
            summary["verified"] += 1
            if abs(float(item.get("priceDelta") or 0)) >= 0.01:
                summary["changed"] += 1
        elif status == "no_product_url":
            summary["no_product_url"] += 1
        else:
            summary["failed"] += 1

    updated.sort(
        key=lambda p: (int(p.get("trendScore", 0)), int(p.get("interestDelta", 0))),
        reverse=True,
    )
    payload["products"] = updated
    payload["last_updated_iso"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    payload["last_updated_label"] = now_utc.strftime("%b %d, %Y").replace(" 0", " ")
    payload["source_mode"] = "vultr_scanner_price_run"
    payload["price_check_summary"] = {
        **summary,
        "run_iso": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": "price_only",
        "runner": "vultr-scanner",
    }
    # Keep a featured pick's price in sync with its pulled price.
    featured = payload.get("featured")
    if isinstance(featured, dict):
        by_id = {p.get("id"): p for p in updated}
        feat = by_id.get(featured.get("product_id"))
        if feat is not None:
            featured["price"] = feat.get("price", featured.get("price"))

    data_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(
        f"Scanner run complete: {summary['attempted']} attempted, "
        f"{summary['verified']} verified, {summary['changed']} price changes, "
        f"{summary['failed']} failed, {summary['no_product_url']} no product URL."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
