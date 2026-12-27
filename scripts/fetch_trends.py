#!/usr/bin/env python3
"""Daily trending Canadian household product updater for MapleAisle Canada.

Features:
- Loads the previous data/products.json snapshot so transient network errors
  never wipe or corrupt the live catalog.
- Fetches optional live Canadian trend signals (Google Trends CA RSS and
  optional SerpApi Google Trends / Shopping lookups when SERPAPI_KEY is set).
- Applies optional affiliate link tagging via environment variables:
    * AFFILIATE_AMAZON_CA_TAG  (e.g., "mapleaisle-20")
    * RAKUTEN_ID               (for Rakuten Advertising deep-link wrapping)
    * IMPACT_ID                (for Impact Radius campaign tracking params)
    * CJ_PID                   (for CJ Affiliate deep-link wrapping)
- Computes daily trendScore, rank, and interestDelta vs. the previous snapshot
  and writes clean JSON to data/products.json.
"""

from __future__ import annotations

import json
import logging
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("mapleaisle.fetch_trends")

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT_DIR / "data" / "products.json"
REQUEST_TIMEOUT = 15

USER_AGENT = (
    "MapleAisleCanadaBot/1.0 (+https://mapleaisle.ca)"
)

# Canadian household keywords used to match live trend feeds against catalog items
HOUSEHOLD_KEYWORDS = (
    "vacuum",
    "bissell",
    "dyson",
    "air fryer",
    "ninja",
    "mop",
    "vileda",
    "thermostat",
    "ecobee",
    "humidifier",
    "levoit",
    "cleaner",
    "pink stuff",
    "bar keepers",
    "ikea",
    "cart",
    "dryer",
    "laundry",
    "tru earth",
    "smart plug",
    "tp-link",
    "tapo",
    "nespresso",
    "coffee",
    "lamp",
    "govee",
    "heated blanket",
    "sunbeam",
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


def fetch_serpapi_ca_signals(api_key: str) -> dict[str, int]:
    """Optional: Query SerpApi Google Trends CA for household interest scores."""
    signals: dict[str, int] = {}
    if not api_key:
        return signals

    query_groups = [
        ("bissell little green", "bissell-little-green"),
        ("ninja crispi", "ninja-crispi-fn100cwh"),
        ("vileda spin mop", "vileda-easywring-rinseclean"),
        ("ecobee thermostat", "ecobee-smart-enhanced"),
        ("levoit humidifier", "levoit-classic-160"),
        ("dyson v8", "dyson-v8-cyclone"),
    ]
    for query, product_id in query_groups:
        try:
            resp = requests.get(
                "https://serpapi.com/search.json",
                params={
                    "engine": "google_trends",
                    "q": query,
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
                    signals[product_id] = int(latest_val)
        except Exception as exc:
            logger.warning("SerpApi signal skipped for '%s': %s", query, exc)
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


def score_and_rank_products(
    products: list[dict[str, Any]],
    rss_titles: list[str],
    serpapi_signals: dict[str, int],
) -> list[dict[str, Any]]:
    """Compute updated trendScore, interestDelta, and store affiliate URLs."""
    rss_blob = " ".join(
        t for t in rss_titles if any(kw in t for kw in HOUSEHOLD_KEYWORDS)
    )
    updated_products: list[dict[str, Any]] = []

    for product in products:
        item = dict(product)
        prev_score = int(item.get("trendScore", 75))
        prev_delta = int(item.get("interestDelta", 50))
        pid = item.get("id", "")

        boost = 0
        # Boost slightly if the brand or first two name tokens appear in live CA trends
        brand_lower = str(item.get("brand", "")).lower()
        name_tokens = [tok for tok in str(item.get("name", "")).lower().split() if len(tok) > 3]
        if rss_blob and (
            (brand_lower and brand_lower in rss_blob)
            or any(tok in rss_blob for tok in name_tokens[:2])
        ):
            boost += 3
            logger.info("Live RSS trend boost (+3) for %s", pid)

        # Blend optional SerpApi 0-100 interest score
        if pid in serpapi_signals:
            api_score = serpapi_signals[pid]
            new_score = max(60, min(99, round(prev_score * 0.6 + api_score * 0.4 + boost)))
        else:
            new_score = max(60, min(99, prev_score + boost))

        delta_change = new_score - prev_score
        item["trendScore"] = new_score
        item["interestDelta"] = max(15, prev_delta + delta_change * 4)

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


def build_snapshot() -> dict[str, Any]:
    """Orchestrate loading previous data, gathering live signals, and scoring."""
    previous = load_previous_snapshot(DATA_FILE)
    rss_titles = fetch_google_trends_ca_rss()
    serpapi_signals = fetch_serpapi_ca_signals(os.getenv("SERPAPI_KEY", "").strip())

    ranked_products = score_and_rank_products(
        previous["products"],
        rss_titles=rss_titles,
        serpapi_signals=serpapi_signals,
    )

    now_utc = datetime.now(timezone.utc)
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
        "products": ranked_products,
    }
    if isinstance(previous.get("featured"), dict):
        featured = dict(previous["featured"])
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
    snapshot = build_snapshot()
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    with DATA_FILE.open("w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    logger.info(
        "Wrote %d products to %s (mode=%s, date=%s)",
        len(snapshot["products"]),
        DATA_FILE,
        snapshot["source_mode"],
        snapshot["last_updated_label"],
    )


if __name__ == "__main__":
    main()
