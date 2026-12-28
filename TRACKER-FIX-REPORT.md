# MapleAisle Canada — Tracker Fix Report

**Date:** Dec 28, 2026 · **Status:** Built and tested locally. **Nothing pushed, deployed, or posted** — Curtis reviews first.
**Architecture (settled by Curtis, Dec 28, ~4:45 a.m. EST):** the site stays on GitHub Pages; the price scanner runs on the Vultr server and pushes updated data to GitHub. GitHub is the pipe that publishes it.

---

## 1. What was wrong

- The catalog was a fixed seed of **16 products**. The daily script reloaded yesterday's list, never added or removed a product, and never checked a store price — `price` was a hand-entered "Typical CA price" carried forward forever. If a sale ended, the site kept showing the sale price.
- Trend scoring was thin: Google Trends CA RSS with a +3 boost on a keyword match, optional SerpApi for only 6 hard-coded products, and a score floor of 60 — scores could only go up, so nothing ever rotated off.

## 2. What changed

### Bigger pool: 16 → 55 products
- **39 new products added, all IKEA Canada**, across Kitchen, Cleaning & Reset, Laundry, Organization, Smart Home, and Cozy Living (cookware set, frying pan, French press, air purifiers, smart plug/bulb, drying racks, storage, throws, and more). One candidate (DIRIGERA hub) was dropped because its price could not be verified — unverified products are left out, always.
- Every new price was **pulled from the live IKEA Canada product page itself** at build time (the page's embedded posted price), and each product's real IKEA product image was downloaded to `assets/products/<id>.jpg` (verified valid JPEGs, 1400×1400).
- The original 16 products and their images are untouched. The pool as a whole covers all 8 retailers (the original 16 carry Walmart.ca, Amazon.ca, Canadian Tire, Best Buy CA, Home Depot CA, Costco.ca, IKEA Canada, Well.ca); the 39 additions are IKEA because IKEA is the retailer whose posted prices can actually be pulled and verified automatically today (see §6).
- Amazon.ca store URLs all still carry `tag=mapleaisle1019-20`.

### Real price tracking — automatic, from the store's own posted price
- New module `scripts/price_check.py`. On **every** run (both modes), for every product with a direct product-page URL (`priceUrl`, or a store URL that points at one product rather than a search/listing page), it fetches that page with a browser user agent and parses the price the store currently posts: IKEA embedded price → JSON-LD offers → `product:price:amount` meta → most-frequent embedded JSON price. A candidate is accepted only if it is a sane CAD amount within 0.2×–5× of the last verified price (guards against accessories/shipping/variant prices).
- **A pulled price that differs from the snapshot replaces it automatically — no manual step.** The change is recorded in `priceDelta`; `priceChecked` (date), `priceSource` (exact page), and `priceCheckStatus` are written on every product. A failed pull keeps the last verified price and records `priceCheckAttempted` + `failed_kept_last_verified`. **A price is never fabricated.**
- Search/listing URLs are never scraped for a price (many products, ambiguous numbers) — those products record `no_product_url`.
- Test run (Dec 28, 2026): **42 of 55 prices verified live**, 5 failed (kept last verified), 8 no direct product URL. Zero prices changed on the test day — the pulled prices matched the snapshot, which is the correct result for unchanged store prices. Sample verified entries:

  | Product | Price (CAD) | Checked | Source |
  |---|---|---|---|
  | ikea-nissafors | $29.99 | 2026-12-28 | ikea.com/ca product page |
  | annons-5-piece-cookware-set | $19.99 | 2026-12-28 | ikea.com/ca product page |
  | skubb-box-set-of-6-white | $9.99 | 2026-12-28 | ikea.com/ca product page |
  | nojig-organizer-plastic-beige | $0.99 | 2026-12-28 | ikea.com/ca product page |
  | ikea-365-frying-pan (non-stick) | $19.99 | 2026-12-28 | ikea.com/ca product page |

- A run summary lands in `data/products.json` under `price_check_summary` (attempted / verified / changed / failed / no-product-URL, run time, mode).

### Real trend tracking — scores move both ways
- Google Trends CA RSS is now matched **per product** (brand + name tokens against all of the day's CA trending titles).
- SerpApi (when `SERPAPI_KEY` is set) now covers **every product** — the query is built from each product's own name; there is no hard-coded list of 6 anymore. SerpApi interest blends 60/40 with the previous score, so a cooling product scores *lower* than yesterday.
- **Decay:** a product with no live trend signal on a full run loses 4 points (floor 35, ceiling 99). Verified in testing: the original products' scores fell 98→94, 96→92, 94→90, 92→88, 90→86 on a no-signal day. Stale items now sink instead of sitting at the top forever.
- Price-only runs do **not** rescore (verified in testing: scores identical before/after), so the frequent price runs can't over-decay scores between daily full refreshes.

### Rotation
- `index.html` fetches `data/products.json` and renders **all** products, ranked by trendScore (its `renderProducts()` sorts by score and assigns ranks). The JSON is kept sorted by score after every run, so the top of the page rotates daily with the scores — that is the rotation; **no index.html change was needed or made for this fix.** (One flag: the offline fallback list embedded inside index.html still contains the original 16 products. It only shows if products.json fails to load; the live site always loads the 55-product JSON. Refreshing that embedded fallback is optional cosmetic work, Curtis's call.)

### Workflow contract kept
- Same output file, same required keys (`id, name, category, price, trendScore, stores`) — the workflow's own validation block was run against the new JSON locally and **passes**; all 55 product images exist on disk.
- Affiliate tagging behaviour (`AFFILIATE_AMAZON_CA_TAG`, `RAKUTEN_ID`, `IMPACT_ID`, `CJ_PID`) is preserved unchanged, and the featured pick's price now syncs automatically with its pulled price.
- The script still aborts rather than writing if the previous snapshot is missing or empty — a network failure can never wipe the catalog.

## 3. How fast do prices update now? (Curtis's requirement: "as a price changes… it gets drawn to the site")

Prices are pulled **automatically from the store's own posted price** — the site price comes from what the store currently posts, never from a hand-entered figure. Two layers now run:

1. **GitHub Actions (live once this is pushed):** the workflow schedule in `.github/workflows/daily-update.yml` now runs **8 times a day**:
   - **06:00 a.m. EST full refresh** (cron `0 11 * * *`) — trending, ranking, and prices.
   - **Price-only runs every 3 hours** (cron `0 2,5,8,14,17,20,23 * * *`) — pull store-posted prices, re-rank, commit, republish.
   A store price drop is picked up on the next run and published the same day.
2. **Vultr scanner (package ready, §5):** every 15–30 minutes — the recommended end state.

**Honest limit on "instant":** mapleaisle.ca is a static GitHub Pages site. There is no live server feed behind it, so a price can only change when something pulls the new price and republishes the site. Each workflow/scanner run does exactly that (pull → update JSON → commit → Pages redeploy, a few minutes end to end). So the real freshness is: **within ~3 hours worst case on GitHub Actions alone, within ~15–30 minutes with the Vultr scanner running** — same-day and automatic, but not literal real-time.

### Options to scan sooner (assessment + recommendation)

1. **GitHub Actions hourly (floor option, no extra cost):** the workflow can run as often as hourly (`0 * * * *`). Already improved to every 3 hours in this build; going hourly is a one-line change. Limits: GitHub cron is approximate (runs can start late or occasionally be skipped under load), and every run republishes the whole site. **This is the floor — it works with zero new infrastructure.**
2. **Vultr scanner (RECOMMENDED — and the architecture Curtis settled on):** the server at 155.138.137.241 already runs 24/7 for his other sites. A cron there runs the scanner every 15–30 minutes and pushes `data/products.json` to GitHub; Pages republishes. Feasibility: **the scanner script runs unchanged on the server** — the package's `scanner.py` is the same logic ported to the Python standard library, so there is nothing to install beyond python3 and git, both already on that class of server. The only missing piece is the push credential (see the blocker in §5). This is the fastest option short of a full host move, and it keeps GitHub Pages as the host.
3. **Official affiliate product/price feeds (best long-term data quality, partial coverage):**
   - **CJ Affiliate (account active, CID 8167054):** CJ offers product catalog feeds for approved advertisers — posted prices delivered as data, no page scraping. Limit: only for advertisers MapleAisle is approved with, and feed setup is per-advertiser.
   - **Rakuten Advertising (account active, SID 4798960):** product feeds exist, but per Rakuten's own channel page, unlocking feeds requires contacting support with the account email, site ID, and channel name (Curtis saw this Dec 28 and passed for now). Coverage is only Rakuten advertisers (e.g. Well.ca).
   - **Amazon Associates (ID mapleaisle1019-20):** the Product Advertising API (PA-API) gives live Amazon.ca prices, but eligibility requires an approved Associates account with qualifying sales — MapleAisle still needs its **3 qualifying sales in 180 days**, so PA-API is **not available yet**. Until then Amazon prices can't be pulled automatically (Amazon also blocks plain page scraping).
   - Recommendation: run the Vultr scanner now; add CJ/Rakuten feeds per retailer as approvals land; revisit PA-API after the Amazon account qualifies.

## 4. Files changed (local only — nothing pushed or deployed)

| File | Change |
|---|---|
| `data/products.json` | 16 → 55 products; price-tracking fields on every product; `price_check_summary`; re-sorted by score |
| `assets/products/*.jpg` | 39 new verified product images (IKEA Canada) |
| `scripts/price_check.py` | **New** — automatic store-posted price pulling/parsing |
| `scripts/fetch_trends.py` | Rewritten — price tracking every run, `--price-only` mode, per-product RSS matching, SerpApi for all products, score decay, featured-price sync |
| `.github/workflows/daily-update.yml` | Schedule: daily 6 a.m. EST full run **plus price-only runs every 3 hours**; run step picks full vs price-only by schedule |
| `vultr-scanner/` | **New** — server deployment package (§5) |
| `TRACKER-FIX-REPORT.md` | This report |
| `index.html` | **Not changed by this fix** (the working-tree diff on it predates this build — the Dec 28 redesign) |

## 5. Vultr scanner package — ready to install

**Location:** `vultr-scanner/` in this repo.

- `scanner.py` — standalone scanner, standard-library only, same parsing logic as `scripts/price_check.py`. **Tested locally Dec 28:** ran end-to-end against a copy of the live data — 55 attempted, 41 verified, 6 failed (kept last verified), 8 no product URL.
- `run_scanner.sh` — pull → scan → commit → push wrapper with an overlap lock.
- `INSTALL.md` — exact install steps, the cron line (`*/30 * * * *` recommended; `*/15` for every 15 minutes), log location (`/var/log/mapleaisle-scanner.log`), and how the push publishes the site.

**Feasibility:** nothing exotic — python3 + git on a server that already hosts his sites; each run is ~15–40 seconds of light HTTP fetches. The scanner runs unchanged from the package.

**⛔ The one blocker, plainly:** pushing to GitHub from the server needs **a GitHub token with write access to that one repo** (fine-grained, Contents read/write on `mapleaisle-canada` only), stored **on the server only** (it ends up in the clone's `.git/config` there). **No token was created in this build** — Curtis creates it with Opal, then step 3 of INSTALL.md wires it in. Everything else in the package works up to the first push.

**Not done:** no deployment to the server, no push to GitHub. Opal deploys with Curtis after review.

## 6. What still cannot be verified automatically (honest list)

Verified live on Dec 28, 2026, with plain HTTP requests:

| Retailer | Result |
|---|---|
| **IKEA Canada** | ✅ Fully readable — posted price + image pulled reliably (42 of 55 products verified, nearly all IKEA) |
| Walmart.ca | ⚠️ Product pages return a bot page (HTTP 200, no price in it) — checks recorded as failed, last verified price kept |
| Best Buy CA | ❌ HTTP 403 |
| Home Depot CA | ❌ HTTP 403 |
| Canadian Tire | ❌ HTTP 403 on search; product pages not yet wired with direct URLs for most items |
| Costco.ca | ❌ Requests time out |
| Amazon.ca | ❌ Returns a stripped interstitial to non-browser clients; PA-API not yet eligible (§3) |
| Well.ca | ⚠️ Partial — pages load inconsistently (one product page read, one truncated); treated as failed when no price parses |

Consequences, stated plainly: for the 8 original products whose stores only expose search links, and the 5 whose stores block the checker, the site price is still the **last verified price** — now visibly dated via `priceChecked` on each product, and flagged `failed_kept_last_verified` / `no_product_url` in the data instead of silently pretending to be fresh. The durable fixes for those are the official feeds in §3 (CJ/Rakuten/PA-API as eligibility lands), not more aggressive scraping.

Also honest: trend data without a SerpApi key is RSS-headline matching plus decay — real movement, but coarse. With `SERPAPI_KEY` set in GitHub secrets, every product gets a true Google Trends CA interest score daily.

## 7. Alternative considered: full move of mapleaisle.ca to the Vultr server

Curtis raised this Dec 28 (~4:44 a.m. EST) and then settled on the scanner architecture instead (~4:45 a.m.). The assessment is kept here as requested.

**What would move:** the static site files (HTML, assets, `data/`) served directly from 155.138.137.241, the same pattern as ledgerbalance.ca and spicejamkitchen.ca on that server. The scanner would run locally on a 15–30 minute cron and write `data/products.json` in place — no GitHub push at all, which **removes the GitHub-token blocker entirely** and gives the fastest possible updates (a price pull is live the moment the file is written).

**What must be preserved exactly in any move:**
- **AdSense:** the snippet in `index.html` and `ads.txt` at the site root for **pub-4218588612797700** must be copied byte-for-byte and stay reachable at `https://mapleaisle.ca/ads.txt`. AdSense is **in Google review right now** — a move that breaks the snippet, ads.txt, or the domain mid-review risks the application. (Both files are present and verified in this repo today.)
- **Google Search Console:** the DNS TXT verification record at Porkbun stays untouched (it's a DNS record, not a file — a host move doesn't affect it as long as DNS edits don't remove it).
- **SEO:** `sitemap.xml`, `robots.txt`, and the canonical URLs must keep pointing at `https://mapleaisle.ca` — they do, since the domain doesn't change, only the host behind it.
- **Amazon tag wiring:** all `tag=mapleaisle1019-20` URLs move with the files, unchanged.
- **HTTPS:** a Let's Encrypt certificate must be issued on the server for mapleaisle.ca (and www) **before** DNS flips, so there is no insecure window.
- **DNS:** at Porkbun, the apex A/AAAA records change from GitHub Pages' IPs to **155.138.137.241** (and www becomes an A/CNAME to the server). **Name servers stay Porkbun's** — that must not change.

**What stops:** the GitHub Actions daily workflow. Recommendation if a move ever happens: **retire the schedule** (keep the workflow file in the repo as a manual backup/deploy path only) — running both would have two systems writing the same data file. The GitHub repo itself stays as the code backup.

**Risks / cons, honestly:**
- **Single point of failure:** if the Vultr server is down, mapleaisle.ca is down — the same exposure his other sites already carry, but GitHub Pages today is independent of that server.
- **Load:** trivial — a static site plus a light scanner is nothing for that server.
- **Migration window:** DNS propagation (TTL 600 at Porkbun, so most visitors switch within ~10–60 minutes, stragglers longer) means two hosts briefly serve the site; the AdSense/SEO items above must be identical on both during the window.
- **Timing risk:** doing this **while AdSense is in review** adds a moving part to the one thing currently being judged by Google.

**Recommendation:** not now. The settled architecture (GitHub Pages + Vultr scanner pushing every 15–30 minutes) gets nearly the same freshness with none of the migration risk, and the full move stays available later — ideally after AdSense approval lands — if Curtis wants everything under one roof.

## 8. Test summary (Dec 28, 2026, local)

- Before: 16 products, no price fields, scores only ever rose.
- After: **55 products**; full run — 42 prices verified live, 0 changed (stores unchanged), scores decayed on no-signal products (98→94 etc.); price-only run — 42 verified, scores untouched; standalone Vultr `scanner.py` — 41 verified against a data copy.
- Workflow validation block: **PASS** on the new JSON. Python syntax: PASS on all scripts. Workflow YAML: PASS.
- Nothing was pushed to GitHub, deployed to Vultr, or posted anywhere.
