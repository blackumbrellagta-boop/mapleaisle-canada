# MapleAisle Canada — Price History Tracking

Built Dec 28, 2026. Commit: **e51201f** ("Price history: per-product recorded
price points, 30-day low + price-drop fields, card badges"), pushed to
`main` via the Vultr server clone (deploy key), on top of 4662961.

## Design chosen

History is stored **inside `data/products.json`**, as a `priceHistory`
array on each product — not in a separate `data/price-history.json`.

Why: two independent writers already read, rewrite and commit
`products.json` on their own schedules — `scripts/fetch_trends.py`
(GitHub Actions, daily full + 3-hourly price-only) and
`vultr-scanner/scanner.py` (Vultr, every 30 min). A side file would have
required changing both commit paths (the workflow's `git add` step and
`run_scanner.sh`) plus the installed server copy, and could silently
fall out of sync. Embedded history rides the existing pipeline
untouched, and `index.html` already fetches `products.json`. Growth is
bounded: points are pruned after 120 days.

### Recorded data (per product)

- `priceHistory`: `[{"date": "YYYY-MM-DD", "price": 129.98}, ...]` —
  one point per day, ascending. A point is recorded **only on a run where
  the price was actually verified at the store** that day (same-day
  re-runs replace that day's point). Failed/blocked checks add no point:
  the price was not observed that day, so claiming it would fabricate
  history.
- Seeded Dec 28, 2026: every one of the 55 products got its first point
  dated **2026-12-28** at its current price (by the tracker's invariant
  the current price is the last verified price — a real recorded price,
  first charted today, not a back-dated claim).

### Derived fields (recomputed every run from the recorded points)

- `lowestPrice30d` / `lowestPrice30dDate` — cheapest recorded point in
  the last 30 days (today included).
- `previousPrice` — most recent recorded point before today (or null).
- `priceDrop` — true when the current price is below `previousPrice`.
- `atLowest30d` — true when an earlier in-window point exists and the
  current price matches or beats it (today set a new 30-day low). False
  while only one day is recorded.
- `priceHistoryDays` — number of distinct recorded days.

Logic lives in `scripts/price_check.py` (`update_price_history`,
`record_price_point`, `price_history_fields`), is called from
`fetch_trends.py` after each price check, and is ported identically
(stdlib-only) into `vultr-scanner/scanner.py`. The installed server copy
at `/opt/mapleaisle-scanner/scanner.py` was updated to match, so the
30-minute Vultr runs maintain history too. Neither writer ever wipes
history: unknown fields ride through their dict copies, and the history
functions only append/replace/prune.

## Frontend (index.html)

In the product grid card's price block, using the existing red/white
maple styling (`bg-maplesoft text-maple border-red-200`, same as the
top-3 rank badge):

- **Price drop badge** — shown when `priceDrop` is true:
  "↓ Price drop — was $X" (down-trend SVG, `previousPrice`).
- **"Lowest in 30 days: $X"** line — shown only once at least **two**
  days are actually recorded (`priceHistoryDays >= 2`), with
  "— at its 30-day low now" appended in maple red when `atLowest30d`.
  On day one the low would just equal today's price for every product,
  so the line stays hidden until the data means something.

No prices, product data, or affiliate tags were changed.

## Files changed

| File | Change |
|---|---|
| `scripts/price_check.py` | Price-history helpers + design notes |
| `scripts/fetch_trends.py` | Calls `update_price_history` after every price check |
| `scripts/seed_price_history.py` | NEW — one-off seed/repair tool (idempotent; only seeds products with no history) |
| `vultr-scanner/scanner.py` | Same helpers ported (stdlib); also installed to `/opt/mapleaisle-scanner/scanner.py` on the server |
| `index.html` | Price-drop badge + 30-day-low line on product cards (based on the live server copy, Skimlinks tag intact) |
| `data/products.json` | Seeded: 55 products × 1 point @ 2026-12-28 (seeded against the server's fresh copy at commit time) |

Verified before pushing: helper unit tests (seed, unverified day, drop,
same-day replace, 30-day window expiry, garbage-history cleaning),
a mocked `fetch_trends.apply_price_checks` integration test, the scanner
port, and `node --check` on the page's main script block.

## Deploy status

- Code + seeded data are **pushed** (commit e51201f). The site
  republishes only on workflow runs (no push trigger).
- At verification time (12:03 UTC, Dec 28) the live
  `https://mapleaisle.ca/data/products.json` was still the 11:41 UTC
  deploy (55 products, no `priceHistory` yet) — expected.
- **Next scheduled run: today 14:00 UTC (9:00 a.m. EST)**, a price-only
  run of "Daily MapleAisle Canada Update & Deploy". It will execute the
  new code and deploy, putting `priceHistory` live. A manual
  `workflow_dispatch` run from the GitHub web UI would publish it
  sooner, if wanted. After that run, the Vultr scanner (every 30 min)
  and the 3-hourly price-only runs keep appending verified points.

## Honest limits

- **History starts today (Dec 28, 2026).** Until more daily points
  accumulate, the "30-day low" is just today's price — which is why the
  site hides the low line until two days are recorded, and why
  `atLowest30d` cannot be true yet. Real 30-day lows exist only after
  30 days of tracking.
- Points appear only for products whose price a run could actually
  verify at the store. Per the tracker-fix findings, that is reliably
  IKEA Canada from GitHub Actions IPs (42/55 on the test run) and very
  few from the Vultr datacenter IP (1/55); the other stores block the
  automated checks, so their histories will grow slowly or stay at the
  seed point until a check gets through. Their displayed prices remain
  the last verified prices, as before.
- `priceDrop` compares against the previous *recorded* day, which may
  be more than one calendar day ago for hard-to-verify products.
