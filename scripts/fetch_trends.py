#!/usr/bin/env python3
"""Daily trending + automatic price updater for MapleAisle Canada.

What this script does on every run:
- Loads the previous data/products.json snapshot so transient network errors
  never wipe or corrupt the live catalog (the run aborts instead).
- AUTOMATIC PRICE TRACKING (scripts/price_check.py): for every product with
  a direct product-page URL, fetches the page and parses the price the store
  currently posts. A pulled price that differs from the snapshot REPLACES it
  automatically — no hand-entered figures, no manual step. Products whose
  price cannot be pulled (store blocks the request, or the product only has
  search/listing links) keep their last verified price and the failed check
  is recorded on the product (priceCheckAttempted / priceCheckStatus).
- BOXING WEEK LABELS (scripts/price_check.py): the product page already
  fetched for the price check is also tested for the store's own Boxing
  Week / Boxing Day label. The flag is persisted on the product
  (boxingWeek / boxingWeekChecked / boxingWeekSource) and cleared only on
  a successful fetch whose page carries no label — a failed fetch keeps
  the last flag state, exactly like prices. The curated list in
  data/boxing-week-overrides.json covers the cases no page scan can see
  (flyer, banner, TV advertising); an active override wins over the scan
  result, and an expired override stops flagging a product it alone held.
- TREND SCORING (full runs only): Google Trends CA RSS matched per product,
  plus SerpApi Google Trends CA interest for EVERY product when SERPAPI_KEY
  is set. Scores move both ways: a product with no live trend signal decays
  each full run, so stale items fall and the daily sort rotates.

Modes:
- Full run (default): price tracking + trend scoring + re-ranking. This is
  the 6 a.m. EST daily refresh.
- --price-only: price tracking + re-ranking only (trend scores untouched).
  The GitHub workflow runs this every 3 hours so a store price drop is
  published the same day, on the next run. The Vultr scanner package runs
  this same mode every 15-30 minutes.

Affiliate tagging (unchanged): AFFILIATE_AMAZON_CA_TAG, RAKUTEN_ID,
IMPACT_ID, CJ_PID environment variables.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from price_check import check_product_price, update_price_history  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("mapleaisle.fetch_trends")

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT_DIR / "data" / "products.json"
BOXING_WEEK_OVERRIDES_FILE = ROOT_DIR / "data" / "boxing-week-overrides.json"
REQUEST_TIMEOUT = 15

USER_AGENT = (
    "MapleAisleCanadaBot/1.0 (+https://mapleaisle.ca)"
)

DECAY_POINTS = 4          # trendScore lost per full run with no live signal
SCORE_FLOOR = 35
SCORE_CEILING = 99

# Fallback household keywords; per-product matching also uses each
# product's own brand and name tokens.
HOUSEHOLD_KEYWORDS = (
    "vacuum", "bissell", "dyson", "air fryer", "ninja", "mop", "vileda",
    "thermostat", "ecobee", "humidifier", "levoit", "cleaner", "pink stuff",
    "bar keepers", "ikea", "cart", "dryer", "laundry", "tru earth",
    "smart plug", "tp-link", "tapo", "nespresso", "coffee", "lamp",
    "govee", "heated blanket", "sunbeam", "kallax", "air purifier",
)


def load_previous_snapshot(path: Path) -> dict[str, Any]:
    """Load the existing snapshot JSON, raising only if it is missing."""
    if not path.exists():
        raise FileNotFoundError(f"Seed snapshot not found at {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data.get("products"), list) or not data["products"]:
        raise ValueError("Existing data/products.json has an empty products list.")
    return data


def fetch_google_trends_ca_rss() -> list[str]:
    """Fetch daily trending search titles from Google Trends Canada RSS feed."""
    url = "https://trends.google.com/trending/rss?geo=CA"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        titles = [
            (elem.text or "").strip().lower()
            for elem in root.findall("./channel/item/title")
            if elem.text
        ]
        logger.info("Fetched %d Google Trends CA RSS titles.", len(titles))
        return titles
    except Exception as exc:
        logger.warning("Google Trends CA RSS unavailable (keeping safe fallback): %s", exc)
        return []


def serpapi_query_for(product: dict[str, Any]) -> str:
    """Build a Google Trends query from the product itself (covers all products)."""
    name = str(product.get("name", "")).replace(",", " ").strip()
    # Keep the query short: brand + first four name words reads naturally.
    words = name.split()
    return " ".join(words[:5]).lower()


def fetch_serpapi_ca_signals(
    api_key: str, products: list[dict[str, Any]]
) -> dict[str, int]:
    """Optional: SerpApi Google Trends CA interest for EVERY catalog product."""
    signals: dict[str, int] = {}
    if not api_key:
        return signals

    def query_one(product: dict[str, Any]) -> tuple[str, int | None]:
        pid = str(product.get("id", ""))
        try:
            resp = requests.get(
                "https://serpapi.com/search.json",
                params={
                    "engine": "google_trends",
                    "q": serpapi_query_for(product),
                    "geo": "CA",
                    "date": "now 7-d",
                    "api_key": api_key,
                },
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            payload = resp.json()
            timeline = payload.get("interest_over_time", {}).get("timeline_data", [])
            if timeline:
                latest_val = timeline[-1].get("values", [{}])[0].get("extracted_value")
                if isinstance(latest_val, (int, float)):
                    return pid, int(latest_val)
        except Exception as exc:
            logger.warning("SerpApi signal skipped for '%s': %s", pid, exc)
        return pid, None

    with ThreadPoolExecutor(max_workers=5) as pool:
        for pid, value in pool.map(query_one, products):
            if value is not None:
                signals[pid] = value
    if signals:
        logger.info("Collected %d SerpApi CA trend signals.", len(signals))
    return signals


def append_query_params(url: str, extra_params: dict[str, str]) -> str:
    """Safely add or override query parameters without breaking existing URLs."""
    parsed = urlparse(url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params.update(extra_params)
    return urlunparse(parsed._replace(query=urlencode(params)))


def apply_affiliate_tag(store_name: str, raw_url: str) -> str:
    """Apply optional affiliate tracking parameters from environment variables."""
    amazon_tag = os.getenv("AFFILIATE_AMAZON_CA_TAG", "").strip()
    rakuten_id = os.getenv("RAKUTEN_ID", "").strip()
    impact_id = os.getenv("IMPACT_ID", "").strip()
    cj_pid = os.getenv("CJ_PID", "").strip()

    normalized = store_name.lower()

    # Amazon Associates Canada
    if "amazon" in normalized and amazon_tag:
        return append_query_params(raw_url, {"tag": amazon_tag})

    # Walmart.ca & The Home Depot Canada (Impact Radius example param)
    if any(k in normalized for k in ("walmart", "home depot")) and impact_id:
        return append_query_params(
            raw_url,
            {"utm_source": "mapleaisle_ca", "irclickid": impact_id},
        )

    # Canadian Tire (CJ Affiliate example tracking tag)
    if "canadian tire" in normalized and cj_pid:
        return append_query_params(
            raw_url,
            {"utm_source": "mapleaisle_ca", "cjevent": cj_pid},
        )

    # Best Buy Canada, Well.ca, Costco.ca (Rakuten / generic redirect pattern)
    if any(k in normalized for k in ("best buy", "well.ca", "costco")) and rakuten_id:
        return (
            f"https://click.linksynergy.com/deeplink?id={quote(rakuten_id)}"
            f"&mid=0&murl={quote(raw_url, safe='')}"
        )

    return raw_url


# ---------------------------------------------------------------------------
# Boxing Week overrides — the curated half of the owner's rule. The scan
# flags a product when the store's own product page says "Boxing Week";
# this list covers the cases a page scan cannot see (a store advertising
# the product as a Boxing Week sale in a flyer, on a banner, or on TV).
# Format: data/boxing-week-overrides.json — {"overrides": [{"productId",
# "store", "ends", "note", optional "starts"}]}. An override is active
# from its "starts" date (if any) through its "ends" date, inclusive, and
# an active override wins over the scan result.
# ---------------------------------------------------------------------------

def load_boxing_week_overrides(
    path: Path = BOXING_WEEK_OVERRIDES_FILE,
) -> dict[str, dict[str, Any]]:
    """Load the curated Boxing Week overrides as {productId: entry}."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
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
    flag (boxingWeekChecked on the result); anything else keeps the last
    flag state — the same rule prices follow.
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
    longer flags a product whose only basis was that override (a product
    the scan itself confirmed keeps its scan flag — the scan step above
    already rewrote its source in that case).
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


def apply_price_checks(
    products: list[dict[str, Any]], today_iso: str
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Pull each product's store-posted price and apply it automatically.

    A successfully pulled price replaces the snapshot price (priceDelta
    records the change). A failed pull keeps the last verified price and
    records the attempt — prices are never invented.
    """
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
            if abs(new_price - old_price) >= 0.01:
                logger.info(
                    "Price auto-updated for %s: %.2f -> %.2f (%s)",
                    item.get("id"), old_price, new_price, result["source"],
                )
        elif result["status"] == "no_product_url":
            item["priceCheckStatus"] = "no_product_url"
            item.setdefault("priceDelta", 0)
        else:
            item["priceCheckStatus"] = "failed_kept_last_verified"
            item.setdefault("priceDelta", 0)
            logger.warning(
                "Price check failed for %s (keeping %.2f): %s",
                item.get("id"), old_price, result.get("detail"),
            )
        # Boxing Week label: persist this run's label result from the page
        # already fetched for the price check. Overrides are merged after
        # all products have been checked (see apply_price_checks).
        apply_boxing_week_result(item, result, today_iso)
        # Price history: record today's point only when the price was
        # actually verified at the store this run; recompute the derived
        # fields (lowestPrice30d, priceDrop, ...) either way. History is
        # never wiped — it rides along in products.json (see price_check.py).
        update_price_history(
            item, today_iso, verified=(result["status"] == "verified")
        )
        item["_price_result"] = result["status"]
        return item

    with ThreadPoolExecutor(max_workers=6) as pool:
        updated = list(pool.map(run_one, products))

    # Curated Boxing Week overrides (flyer/banner/TV cases the page scan
    # cannot see) win over the scan result.
    apply_boxing_week_overrides(
        updated, load_boxing_week_overrides(), today_iso
    )

    for item in updated:
        status = item.pop("_price_result")
        summary["attempted"] += 1
        if status == "verified":
            summary["verified"] += 1
            if abs(float(item.get("priceDelta") or 0)) >= 0.01:
                summary["changed"] += 1
        elif status == "no_product_url":
            summary["no_product_url"] += 1
        else:
            summary["failed"] += 1
    return updated, summary


def score_and_rank_products(
    products: list[dict[str, Any]],
    rss_titles: list[str],
    serpapi_signals: dict[str, int],
) -> list[dict[str, Any]]:
    """Recompute trendScore (up AND down), interestDelta, and store URLs."""
    rss_blob = " ".join(rss_titles)
    household_blob = " ".join(
        t for t in rss_titles if any(kw in t for kw in HOUSEHOLD_KEYWORDS)
    )
    updated_products: list[dict[str, Any]] = []

    for product in products:
        item = dict(product)
        prev_score = int(item.get("trendScore", 75))
        prev_delta = int(item.get("interestDelta", 50))
        pid = item.get("id", "")

        brand_lower = str(item.get("brand", "")).lower()
        name_tokens = [
            tok for tok in str(item.get("name", "")).lower().split() if len(tok) > 3
        ]
        rss_hit = bool(rss_blob) and (
            (brand_lower and brand_lower in rss_blob)
            or any(tok in rss_blob for tok in name_tokens[:3])
        )
        household_hit = bool(household_blob) and (
            (brand_lower and brand_lower in household_blob)
            or any(tok in household_blob for tok in name_tokens[:3])
        )

        if pid in serpapi_signals:
            # SerpApi interest blends in both directions — a cooling product
            # scores lower than yesterday, a heating one scores higher.
            api_score = serpapi_signals[pid]
            new_score = round(prev_score * 0.6 + api_score * 0.4)
            if rss_hit:
                new_score += 2
        elif rss_hit or household_hit:
            new_score = prev_score + 3
        else:
            # No live signal today: decay so stale items rotate down.
            new_score = prev_score - DECAY_POINTS

        new_score = max(SCORE_FLOOR, min(SCORE_CEILING, new_score))
        delta_change = new_score - prev_score
        item["trendScore"] = new_score
        item["interestDelta"] = max(5, min(200, prev_delta + delta_change * 4))

        # Tag store URLs safely with configured affiliate env vars
        tagged_stores = []
        for store in item.get("stores", []):
            base_url = store.get("base_url") or store.get("url", "")
            tagged_stores.append(
                {
                    "name": store.get("name", ""),
                    "url": apply_affiliate_tag(store.get("name", ""), base_url),
                }
            )
        item["stores"] = tagged_stores
        updated_products.append(item)

    updated_products.sort(
        key=lambda p: (int(p.get("trendScore", 0)), int(p.get("interestDelta", 0))),
        reverse=True,
    )
    return updated_products


def format_updated_label(dt: datetime) -> str:
    """Format UTC timestamp as clean editorial label, e.g. 'Dec 27, 2026'."""
    return dt.strftime("%b %d, %Y").replace(" 0", " ")


def build_snapshot(price_only: bool = False) -> dict[str, Any]:
    """Orchestrate: load snapshot, pull prices, score (full runs), rank."""
    previous = load_previous_snapshot(DATA_FILE)
    now_utc = datetime.now(timezone.utc)
    today_iso = now_utc.strftime("%Y-%m-%d")

    # 1. Automatic store-posted price tracking — every run, both modes.
    priced_products, price_summary = apply_price_checks(previous["products"], today_iso)

    # 2. Trend scoring — full runs only, so the 3-hourly price runs and the
    #    15-30 minute Vultr scanner do not over-decay scores between the
    #    daily full refreshes.
    if price_only:
        ranked_products = sorted(
            priced_products,
            key=lambda p: (int(p.get("trendScore", 0)), int(p.get("interestDelta", 0))),
            reverse=True,
        )
        mode = "price_only"
    else:
        rss_titles = fetch_google_trends_ca_rss()
        serpapi_signals = fetch_serpapi_ca_signals(
            os.getenv("SERPAPI_KEY", "").strip(), priced_products
        )
        ranked_products = score_and_rank_products(
            priced_products,
            rss_titles=rss_titles,
            serpapi_signals=serpapi_signals,
        )
        if serpapi_signals and rss_titles:
            mode = "live_rss_and_serpapi"
        elif serpapi_signals:
            mode = "live_serpapi"
        elif rss_titles:
            mode = "live_rss_enriched"
        else:
            mode = "preserved_snapshot"

    snapshot: dict[str, Any] = {
        "schema_version": "1.0",
        "region": "CA",
        "currency": "CAD",
        "last_updated_iso": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_updated_label": format_updated_label(now_utc),
        "source_mode": mode,
        "price_check_summary": {
            **price_summary,
            "run_iso": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mode": "price_only" if price_only else "full",
        },
        "products": ranked_products,
    }
    if isinstance(previous.get("featured"), dict):
        featured = dict(previous["featured"])
        # Keep the featured pick's price in sync with its pulled price.
        by_id = {p.get("id"): p for p in ranked_products}
        feat_product = by_id.get(featured.get("product_id"))
        if feat_product is not None:
            featured["price"] = feat_product.get("price", featured.get("price"))
        if featured.get("ctaUrl"):
            featured["ctaUrl"] = apply_affiliate_tag(
                str(featured.get("ctaLabel", "")),
                str(featured["ctaUrl"]),
            )
        if isinstance(featured.get("secondaryStore"), dict) and featured["secondaryStore"].get("url"):
            sec = dict(featured["secondaryStore"])
            sec["url"] = apply_affiliate_tag(str(sec.get("name", "")), str(sec["url"]))
            featured["secondaryStore"] = sec
        snapshot["featured"] = featured
    return snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description="MapleAisle Canada daily updater")
    parser.add_argument(
        "--price-only",
        action="store_true",
        help="Pull store-posted prices and re-rank only; skip trend rescoring.",
    )
    args = parser.parse_args()

    snapshot = build_snapshot(price_only=args.price_only)
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    with DATA_FILE.open("w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    logger.info(
        "Wrote %d products to %s (mode=%s, prices verified=%d/%d, date=%s)",
        len(snapshot["products"]),
        DATA_FILE,
        snapshot["source_mode"],
        snapshot["price_check_summary"]["verified"],
        snapshot["price_check_summary"]["attempted"],
        snapshot["last_updated_label"],
    )

    # Keep the SEO JSON-LD ItemList in index.html in sync with the catalog
    # just written, so the structured data never goes stale.
    try:
        from update_structured_data import update_structured_data

        if update_structured_data():
            logger.info("Updated JSON-LD ItemList in %s", ROOT_DIR / "index.html")
    except Exception:
        logger.exception("Failed to sync JSON-LD structured data in index.html")

    # Keep the Boxing Week page and the homepage rail in sync with the
    # same tracked data, so a product is listed exactly while its store
    # advertises it as a Boxing Week sale (scan flag or active override).
    try:
        from build_boxing_week import build_boxing_week

        summary = build_boxing_week()
        if summary["changed"]:
            logger.info(
                "Rebuilt Boxing Week page (%d Boxing Week sale product(s)); changed: %s",
                summary["deals"],
                ", ".join(summary["changed"]),
            )
    except Exception:
        logger.exception("Failed to rebuild Boxing Week page")

    # Keep the Winter deals page and the homepage Winter rail in sync with
    # the same tracked data, under the same honesty rule as Boxing Week:
    # only a genuine tracked drop is ever presented as a deal.
    try:
        from build_winter import build_winter

        summary = build_winter()
        if summary["changed"]:
            logger.info(
                "Rebuilt Winter page (%d winter product(s), %d qualifying deal(s)); changed: %s",
                summary["winter"],
                summary["deals"],
                ", ".join(summary["changed"]),
            )
    except Exception:
        logger.exception("Failed to rebuild Winter page")


if __name__ == "__main__":
    main()
