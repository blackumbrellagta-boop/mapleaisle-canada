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
from datetime import datetime, timezone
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


def check_product_price(product: dict[str, Any]) -> dict[str, Any]:
    urls = candidate_urls(product)
    if not urls:
        return {"status": "no_product_url", "price": None, "source": None,
                "detail": "No direct product-page URL."}
    reference = float(product.get("price") or 0)
    errors: list[str] = []
    for url in urls:
        try:
            html_text = fetch(url)
            price = parse_price_from_html(html_text, reference)
            if price is not None:
                return {"status": "verified", "price": price, "source": url, "detail": "ok"}
            errors.append(f"{url} -> 200 but no plausible price parsed")
        except Exception as exc:
            errors.append(f"{url} -> {type(exc).__name__}: {exc}")
    return {"status": "failed", "price": None, "source": urls[0],
            "detail": "; ".join(errors)[:400]}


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
        item["_status"] = result["status"]
        return item

    with ThreadPoolExecutor(max_workers=6) as pool:
        updated = list(pool.map(run_one, products))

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
