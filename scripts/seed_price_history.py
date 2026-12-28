#!/usr/bin/env python3
"""Seed / repair price history in data/products.json.

For every product that has no recorded priceHistory yet, this records the
first point: the product's current price (which, by the tracker's
invariant, is its last verified price) on the seed date. Products that
already have history are left untouched except that their derived fields
(lowestPrice30d, previousPrice, priceDrop, atLowest30d, priceHistoryDays)
are recomputed. Nothing is back-dated and no price is invented — the
seed honestly says "tracking started on this date".

Usage:
    python3 scripts/seed_price_history.py [--date YYYY-MM-DD]
        [--data data/products.json]

Default seed date: today (UTC). First run: Dec 28, 2026.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from price_check import update_price_history  # noqa: E402

ROOT_DIR = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed MapleAisle price history")
    parser.add_argument(
        "--date",
        default=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        help="Seed date (YYYY-MM-DD); default: today (UTC).",
    )
    parser.add_argument(
        "--data",
        default=str(ROOT_DIR / "data" / "products.json"),
        help="Path to products.json.",
    )
    args = parser.parse_args()

    data_path = Path(args.data)
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    products = payload.get("products")
    if not isinstance(products, list) or not products:
        print("ERROR: products.json has no products; refusing to write.", file=sys.stderr)
        return 1

    seeded = 0
    for product in products:
        had_history = bool(product.get("priceHistory"))
        # verified=False: no store pull happened here; products without
        # history get their one seed point at the current price, products
        # with history only get their derived fields recomputed.
        update_price_history(product, args.date, verified=False)
        if not had_history:
            seeded += 1

    data_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(
        f"Price history seeded for {seeded} product(s) on {args.date}; "
        f"{len(products)} products total in {data_path}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
