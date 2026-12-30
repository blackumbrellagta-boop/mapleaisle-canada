#!/usr/bin/env python3
"""Generate the Boxing Week page and the homepage Boxing Week rail.

The owner's rule (Dec 30, 2026): a product earns a place on the Boxing
Week page the moment its store advertises it as a Boxing Week sale — on
its site, in a flyer, on TV, whichever. The store's own "Boxing Week
sale" label is what qualifies a product — NOT a tracked price drop.

A product qualifies when either:

  * its record in data/products.json carries ``boxingWeek: true`` — set
    by the price scan (scripts/price_check.py) when the store's own
    product page carries a Boxing Week / Boxing Day label, and persisted
    by scripts/fetch_trends.py; or
  * an active entry for it exists in data/boxing-week-overrides.json —
    the curated list for flyer / banner / TV cases no page scan can see
    (an override is active from its optional "starts" date through its
    "ends" date, inclusive).

fetch_trends.py already merges active overrides into products.json on
every run; this builder ALSO reads the override file itself, so running
it standalone can never drop an override product whose flag has not been
persisted yet, and an expired override stops listing here even before
the next scan run clears the persisted flag.

Nothing is invented here: each card shows the product's tracked CAD
price, and the previously tracked price struck through only when one was
actually recorded above the current price. No discount percentage, sale
end date or stock claim is ever fabricated.

Outputs:
  * boxing-week.html  — the dedicated Boxing Week page (SEO + OG + JSON-LD).
  * index.html        — the Boxing Week rail between the BOXING-WEEK-RAIL
                        markers (inserted on first run, replaced after).
  * sitemap.xml       — gains the boxing-week.html entry if missing.

Idempotent. Also imported by scripts/fetch_trends.py, which calls
build_boxing_week() after every run that writes products.json, in the same
guarded way as update_structured_data(), so the page can never drift from
the tracked data.

Usage:
    python3 scripts/build_boxing_week.py [--root /path/to/repo]
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import date
from pathlib import Path

SITE_BASE = "https://mapleaisle.ca/"
PAGE_URL = "https://mapleaisle.ca/boxing-week.html"
RAIL_START = "<!-- BOXING-WEEK-RAIL:START -->"
RAIL_END = "<!-- BOXING-WEEK-RAIL:END -->"
DISCOVER_ANCHOR = "<!-- ==================== DISCOVER VIEW ==================== -->"
OVERRIDES_FILE = "data/boxing-week-overrides.json"

PAGE_TITLE = (
    "Boxing Week Deals Canada — Boxing Week Sales & Extended Boxing Week "
    "Sales | MapleAisle Canada"
)
PAGE_DESCRIPTION = (
    "Boxing Week and extended Boxing Week sales in Canada. MapleAisle "
    "Canada tracks household products daily at Canadian retailers and "
    "lists a product here the moment its store advertises it as a Boxing "
    "Week sale — prices in CAD, with direct links to Canadian retailers."
)


def load_overrides(root: Path) -> dict[str, dict]:
    """Load data/boxing-week-overrides.json as {productId: entry}."""
    try:
        raw = json.loads((root / OVERRIDES_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = raw.get("overrides") if isinstance(raw, dict) else raw
    out: dict[str, dict] = {}
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and entry.get("productId"):
                out[str(entry["productId"])] = entry
    return out


def _override_active(entry: dict, today_iso: str) -> bool:
    starts = str(entry.get("starts") or "")[:10]
    ends = str(entry.get("ends") or "")[:10]
    if starts and today_iso < starts:
        return False
    if ends and today_iso > ends:
        return False
    return True


def qualifies_as_boxing_week(
    product: dict, overrides: dict[str, dict] | None = None, today_iso: str = ""
) -> bool:
    """True when the store advertises this product as a Boxing Week sale.

    Either the scan flag on the record (boxingWeek is true and was not
    left behind by an override that has since expired) or an active
    curated override for the product.
    """
    overrides = overrides or {}
    today_iso = today_iso or date.today().isoformat()
    entry = overrides.get(str(product.get("id") or ""))
    if entry is not None:
        if _override_active(entry, today_iso):
            return True
        if product.get("boxingWeekSource") == "override":
            # Its only basis was this override, and the override expired.
            return False
    return product.get("boxingWeek") is True


def sale_facts(product: dict) -> dict:
    """Display facts for a Boxing Week product. Nothing invented.

    - store: the retailer whose price is tracked (priceSource), falling
      back to the first listed store when priceSource holds a URL (the
      price checker stores the checked page URL there on verified runs).
    - url: the direct product link (priceUrl), else the first store URL.
    - previous: the previously tracked price, only when one was recorded
      above the current price (shown struck through); otherwise None.
    """
    current = float(product["price"])
    stores = product.get("stores") or []
    source = str(product.get("priceSource") or "").strip()
    if source and not source.startswith("http"):
        store = source
    elif stores:
        store = str(stores[0].get("name", ""))
    else:
        store = ""
    url = str(product.get("priceUrl") or "").strip()
    if not url and stores:
        url = str(stores[0].get("url", ""))
    previous = product.get("previousPrice")
    try:
        previous = float(previous) if previous is not None else None
    except (TypeError, ValueError):
        previous = None
    if previous is not None and previous <= current:
        previous = None
    return {"current": current, "previous": previous, "store": store, "url": url}


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _product_jsonld(position: int, product: dict) -> dict:
    image = str(product.get("image", ""))
    if image and not image.startswith("http"):
        image = SITE_BASE + image.lstrip("/")
    offers_url = sale_facts(product)["url"]
    item = {
        "@type": "Product",
        "name": product["name"],
        "brand": {"@type": "Brand", "name": product["brand"]},
        "image": image,
    }
    description = str(product.get("description", "")).strip()
    if description:
        item["description"] = description
    item["category"] = product["category"]
    item["offers"] = {
        "@type": "Offer",
        "priceCurrency": "CAD",
        "price": f"{float(product['price']):.2f}",
        "url": offers_url,
    }
    return {"@type": "ListItem", "position": position, "item": item}


def _sale_card(product: dict) -> str:
    facts = sale_facts(product)
    name = html.escape(str(product["name"]))
    image = html.escape(str(product.get("image", "")), quote=True)
    store = html.escape(facts["store"])
    url = html.escape(facts["url"], quote=True)
    was = ""
    if facts["previous"] is not None:
        was = (
            f'<span class="text-sm text-muted line-through tabular ml-2">'
            f"{_money(facts['previous'])}</span>"
        )
    return f"""      <article class="bg-white border border-borderline rounded-2xl overflow-hidden card-lift flex flex-col">
        <div class="relative h-44 bg-white flex items-center justify-center border-b border-borderline/70 overflow-hidden">
          <img src="{image}" alt="{name}" class="max-h-full max-w-full object-contain" loading="lazy" />
        </div>
        <div class="p-4 flex flex-col flex-1">
          <span class="self-start text-[11px] font-extrabold tracking-wide uppercase bg-maple text-white rounded-full px-2.5 py-1 mb-2">Boxing Week Sale</span>
          <h3 class="font-bold text-[15px] leading-snug text-ink mb-1">{name}</h3>
          <p class="text-xs text-muted mb-3">{store}</p>
          <p class="mt-auto"><span class="text-2xl font-extrabold text-ink tabular">{_money(facts['current'])}</span>{was}</p>
          <a href="{url}" target="_blank" rel="noopener sponsored" class="mt-3 inline-flex justify-center px-4 py-2.5 rounded-full bg-maple text-white text-sm font-bold">See it at {store}</a>
        </div>
      </article>"""


def _rail(deals: list[dict], tracked_count: int, retailer_count: int) -> str:
    if deals:
        top = deals[:3]
        cards = []
        for product in top:
            facts = sale_facts(product)
            name = html.escape(str(product["name"]))
            image = html.escape(str(product.get("image", "")), quote=True)
            was = ""
            if facts["previous"] is not None:
                was = f' <span class="line-through">{_money(facts["previous"])}</span>'
            cards.append(
                f'<a href="boxing-week.html" class="flex items-center gap-3 bg-white '
                f'rounded-xl px-3 py-2.5 shadow-sm hover:shadow chip-transition min-w-[240px]">'
                f'<img src="{image}" alt="{name}" class="w-11 h-11 object-contain shrink-0" loading="lazy" />'
                f'<span class="min-w-0"><span class="block text-[13px] font-semibold text-ink truncate">{name}</span>'
                f'<span class="block text-[13px] text-muted tabular">{_money(facts["current"])}'
                f'{was}</span></span></a>'
            )
        headline = f"{len(deals)} Boxing Week sale product{'s' if len(deals) != 1 else ''} right now"
        sub = "Products Canadian stores are advertising as Boxing Week sales right now — pulled in the moment a store puts its Boxing Week label on them."
        cards_html = (
            '<div class="flex gap-3 overflow-x-auto no-scrollbar pb-1 mt-3">'
            + "".join(cards)
            + "</div>"
        )
    else:
        headline = "Boxing Week sale tracking is live"
        sub = (
            f"We are tracking {tracked_count} products across {retailer_count} "
            "Canadian retailers. The moment a store advertises one of them "
            "as a Boxing Week sale, it appears on the Boxing Week page."
        )
        cards_html = ""
    return f"""{RAIL_START}
    <section aria-label="Boxing Week deals" class="relative overflow-hidden rounded-2xl mb-6 shadow-lg" style="background: linear-gradient(100deg, #7A1F1F 0%, #B91C1C 50%, #D80621 100%); box-shadow: 0 12px 28px -10px rgba(185,28,28,.4);">
      <div class="relative px-5 sm:px-7 py-5">
        <div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          <div>
            <h2 class="text-white text-xl sm:text-2xl font-extrabold tracking-wide" style="text-shadow: 0 1px 2px rgba(0,0,0,.25);">Boxing Week Deals — Canada</h2>
            <p class="text-white/90 text-sm mt-1 max-w-2xl">{html.escape(sub)}</p>
          </div>
          <a href="boxing-week.html" class="inline-flex items-center px-4 py-2.5 rounded-full bg-white text-sm font-extrabold shadow-sm shrink-0" style="color:#B91C1C;">{html.escape(headline)} →</a>
        </div>
        {cards_html}
      </div>
    </section>
    {RAIL_END}"""


FLOAT_BUTTONS_HTML = """<style>
  .ma-float-stack {
    position: fixed; right: 20px;
    bottom: calc(88px + env(safe-area-inset-bottom, 0px));
    z-index: 40; display: flex; flex-direction: column; align-items: flex-end; gap: 10px;
    opacity: 0; visibility: hidden; transform: translateY(8px);
    transition: opacity 200ms ease, transform 200ms ease, visibility 200ms;
  }
  .ma-float-stack.ma-show { opacity: 1; visibility: visible; transform: translateY(0); }
  .ma-float-btn {
    background: #1B2D4B; color: #FFFFFF; border: none; cursor: pointer;
    box-shadow: 0 10px 24px -10px rgba(27, 45, 75, 0.55);
    font-family: 'Inter', ui-sans-serif, system-ui, -apple-system, sans-serif;
    display: inline-flex; align-items: center; justify-content: center;
    transition: background-color 150ms ease, transform 150ms ease;
    -webkit-tap-highlight-color: transparent;
  }
  .ma-float-btn:hover { background: #274268; }
  .ma-float-btn:active { transform: scale(0.96); }
  .ma-float-btn:focus-visible { outline: 2px solid #1B2D4B; outline-offset: 2px; }
  .ma-float-top { width: 48px; height: 48px; border-radius: 999px; }
</style>
<div class="ma-float-stack" id="maFloatStack">
  <button type="button" class="ma-float-btn ma-float-top" id="maTopBtn" aria-label="Back to top">
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5"/><path d="M5 12l7-7 7 7"/></svg>
  </button>
</div>
<script>
  (function () {
    var stack = document.getElementById('maFloatStack');
    if (!stack) return;
    var reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var behavior = reduceMotion ? 'auto' : 'smooth';
    function onScroll() {
      if (window.scrollY > 400) { stack.classList.add('ma-show'); }
      else { stack.classList.remove('ma-show'); }
    }
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
    document.getElementById('maTopBtn').addEventListener('click', function () {
      window.scrollTo({ top: 0, behavior: behavior });
    });
  })();
</script>"""


def _page(deals: list[dict], payload: dict, retailer_names: list[str]) -> str:
    tracked_count = len(payload.get("products") or [])
    updated_label = html.escape(str(payload.get("last_updated_label", "")))
    retailers = ", ".join(html.escape(n) for n in retailer_names)
    graph: list[dict] = [
        {
            "@type": "WebPage",
            "name": PAGE_TITLE,
            "url": PAGE_URL,
            "inLanguage": "en-CA",
            "description": PAGE_DESCRIPTION,
            "isPartOf": {"@type": "WebSite", "name": "MapleAisle Canada", "url": SITE_BASE},
        }
    ]
    if deals:
        graph.append(
            {
                "@type": "ItemList",
                "name": "Boxing Week Deals in Canada — Boxing Week Sales",
                "itemListElement": [
                    _product_jsonld(i + 1, p) for i, p in enumerate(deals)
                ],
            }
        )
    jsonld = json.dumps({"@context": "https://schema.org", "@graph": graph}, indent=2, ensure_ascii=False)

    if deals:
        grid = (
            '<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5">\n'
            + "\n".join(_sale_card(p) for p in deals)
            + "\n      </div>"
        )
        status_block = (
            f'<p class="text-sm text-muted mb-5">Showing {len(deals)} product'
            f"{'s' if len(deals) != 1 else ''} that stores are advertising as "
            f"Boxing Week sales right now, out of {tracked_count} products "
            "tracked daily.</p>"
        )
    else:
        grid = ""
        status_block = f"""<div class="bg-white border border-borderline rounded-2xl p-8 text-center">
        <h2 class="font-bold text-lg text-ink mb-2">No Boxing Week sales flagged yet</h2>
        <p class="text-sm text-muted max-w-2xl mx-auto">Our tracker checks the stores every day. The moment a store advertises one of the {tracked_count} products we track as a Boxing Week sale, it appears here automatically — nothing is listed here before that happens, and we won’t fake any.</p>
        <a href="index.html" class="inline-flex items-center mt-5 px-5 py-2.5 rounded-full bg-maple text-white text-sm font-bold">Browse all {tracked_count} trending products</a>
      </div>"""

    return f"""<!DOCTYPE html>
<html lang="en-CA">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(PAGE_TITLE)}</title>
  <link rel="icon" type="image/png" href="logo.png" />
  <meta name="description" content="{html.escape(PAGE_DESCRIPTION, quote=True)}" />
  <meta name="robots" content="index, follow" />
  <link rel="canonical" href="{PAGE_URL}" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="MapleAisle Canada" />
  <meta property="og:title" content="{html.escape(PAGE_TITLE, quote=True)}" />
  <meta property="og:description" content="{html.escape(PAGE_DESCRIPTION, quote=True)}" />
  <meta property="og:url" content="{PAGE_URL}" />
  <meta property="og:image" content="https://mapleaisle.ca/logo.png" />
  <meta name="twitter:card" content="summary" />
  <meta name="twitter:title" content="{html.escape(PAGE_TITLE, quote=True)}" />
  <meta name="twitter:description" content="{html.escape(PAGE_DESCRIPTION, quote=True)}" />
  <meta name="twitter:image" content="https://mapleaisle.ca/logo.png" />
  <script type="application/ld+json">
{jsonld}
  </script>
  <script src="https://cdn.tailwindcss.com/3.4.17"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet" />
  <script>
    tailwind.config = {{
      theme: {{
        extend: {{
          fontFamily: {{ sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'sans-serif'] }},
          colors: {{
            canvas: '#F8F7F4', surface: '#FFFFFF', ink: '#1C242B', muted: '#52606D',
            borderline: '#E6E3DC', emeraldca: '#047857', emeraldsoft: '#ECFDF5',
            maple: '#B91C1C', maplesoft: '#FEF2F2',
          }}
        }}
      }}
    }};
  </script>
  <style>
    body {{ background-color: #F8F7F4; color: #1C242B; font-family: 'Inter', ui-sans-serif, system-ui, -apple-system, sans-serif; -webkit-font-smoothing: antialiased; }}
    .tabular {{ font-variant-numeric: tabular-nums; }}
    .no-scrollbar::-webkit-scrollbar {{ display: none; }}
    .no-scrollbar {{ -ms-overflow-style: none; scrollbar-width: none; }}
    .card-lift {{ transition: transform 180ms ease, box-shadow 180ms ease, border-color 180ms ease; }}
    .card-lift:hover {{ transform: translateY(-2px); box-shadow: 0 10px 24px -10px rgba(28, 36, 43, 0.10); border-color: #D2CEC4; }}
    .chip-transition {{ transition: background-color 150ms ease, color 150ms ease, border-color 150ms ease; }}
  </style>
</head>
<body class="min-h-screen flex flex-col">

  <header class="sticky top-0 z-30 bg-white/95 backdrop-blur border-b border-borderline">
    <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-3">
      <a href="index.html" class="flex items-center gap-2.5 shrink-0" aria-label="MapleAisle Canada home">
        <img src="logo.png" alt="MapleAisle Canada" class="w-9 h-9 object-contain" />
        <span class="font-extrabold text-lg text-ink">MapleAisle <span class="text-maple">Canada</span></span>
      </a>
      <nav class="flex items-center gap-2">
        <a href="index.html" class="px-3.5 py-2 rounded-full text-sm font-semibold text-muted hover:text-ink chip-transition">Trending Today</a>
        <a href="boxing-week.html" class="px-3.5 py-2 rounded-full text-sm font-semibold bg-maplesoft text-maple">Boxing Week Deals</a>
      </nav>
    </div>
  </header>

  <main class="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-6 sm:py-8">
    <!-- Store Bar: one tracked button per featured store (static; outside every auto-patched region) -->
    <section aria-label="Shop by store" class="mb-6">
      <div class="flex items-center gap-2 overflow-x-auto no-scrollbar pb-1">
        <span class="shrink-0 text-[11px] sm:text-xs font-bold uppercase tracking-widest text-muted mr-1">Shop by store</span>
        <a href="https://www.amazon.ca/?tag=mapleaisle1019-20" target="_blank" rel="noopener sponsored" class="shrink-0 inline-flex items-center px-3.5 py-1.5 rounded-full text-xs sm:text-sm font-semibold border border-borderline bg-white text-ink hover:border-emeraldca chip-transition"><img src="assets/stores/amazon.png" alt="Amazon.ca" class="h-[26px] w-auto"></a>
        <a href="https://www.walmart.ca" target="_blank" rel="noopener sponsored" class="shrink-0 inline-flex items-center px-3.5 py-1.5 rounded-full text-xs sm:text-sm font-semibold border border-borderline bg-white text-ink hover:border-emeraldca chip-transition gap-1.5"><img src="assets/stores/walmart-spark.svg" alt="" class="h-[20px] w-auto"><img src="assets/stores/walmart-wordmark.svg" alt="Walmart Canada" class="h-[22px] w-auto"></a>
        <a href="https://www.bestbuy.ca" target="_blank" rel="noopener sponsored" class="shrink-0 inline-flex items-center px-3.5 py-1.5 rounded-full text-xs sm:text-sm font-semibold border border-borderline bg-white text-ink hover:border-emeraldca chip-transition gap-2"><img src="assets/stores/bestbuy.png" alt="" class="h-[24px] w-auto"><span>Best Buy Canada</span></a>
        <a href="https://www.homedepot.ca" target="_blank" rel="noopener sponsored" class="shrink-0 inline-flex items-center px-3.5 py-1.5 rounded-full text-xs sm:text-sm font-semibold border border-borderline bg-white text-ink hover:border-emeraldca chip-transition"><img src="assets/stores/homedepot.png" alt="The Home Depot Canada" class="h-[26px] w-auto"></a>
        <a href="https://ca.govee.com" target="_blank" rel="noopener sponsored" class="shrink-0 inline-flex items-center px-3.5 py-1.5 rounded-full text-xs sm:text-sm font-semibold border border-borderline bg-white text-ink hover:border-emeraldca chip-transition gap-2"><img src="assets/stores/govee.png" alt="" class="h-[24px] w-auto"><span>Govee</span></a>
      </div>
    </section>
    <div class="relative overflow-hidden rounded-2xl mb-6 shadow-lg" style="background: linear-gradient(100deg, #A90419 0%, #D80621 45%, #EE243F 100%); box-shadow: 0 12px 28px -10px rgba(216,6,33,.45);">
      <div class="relative px-5 sm:px-7 py-6">
        <h1 class="text-white text-2xl sm:text-4xl font-extrabold tracking-wide" style="text-shadow: 0 1px 2px rgba(0,0,0,.25);">Boxing Week Deals in Canada</h1>
        <p class="text-white/95 text-sm sm:text-base mt-2 max-w-3xl">Boxing Day and extended Boxing Week sales, checked against real tracked prices. MapleAisle Canada tracks household products every day at Canadian retailers — {retailers} — and a product appears here the moment a store advertises it as a Boxing Week sale — the store's own Boxing Week label is what earns it a place on this page. Prices in CAD. Tracking data as of {updated_label}.</p>
      </div>
    </div>

    <section class="bg-white border border-borderline rounded-2xl p-5 sm:p-6 mb-6">
      <h2 class="font-bold text-base text-ink mb-2">How a deal earns its place here</h2>
      <p class="text-sm text-muted leading-relaxed">When a store puts a product in its Boxing Week sale, that product belongs here. MapleAisle Canada tracks household products every day at Canadian retailers, and the moment one of those stores advertises a tracked product as a Boxing Week sale — on its site or in its flyers — we pull it onto this page with the price we track for it. MapleAisle Canada does not sell these products; the buttons on each card take you to the retailer, where the final price and availability are confirmed.</p>
    </section>

    {status_block}
    {grid}

    <section class="mt-8 bg-white border border-borderline rounded-2xl p-5 sm:p-6">
      <h2 class="font-bold text-base text-ink mb-2">Extended Boxing Week sales, tracked daily</h2>
      <p class="text-sm text-muted leading-relaxed">In Canada, Boxing Day deals now stretch well past December 26 into extended Boxing Week sales that run into the new year. Stores keep adding products to their Boxing Week sales through the whole period — and the moment a store advertises one of the products we track as a Boxing Week sale, this page is where it shows up, at the price we track for it. Looking for everything that is trending right now, deal or not? Browse the full daily list on the <a href="index.html" class="font-semibold text-emeraldca hover:underline">MapleAisle Canada homepage</a>.</p>
    </section>
  </main>

  <footer class="border-t border-borderline bg-white/80 mt-8">
    <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
      <p class="text-[11.5px] leading-relaxed text-muted max-w-4xl">
        Disclosure: MapleAisle Canada participates in affiliate programs, including the Amazon Services LLC Associates Program. As an Amazon Associate and affiliate partner, we earn from qualifying purchases at no extra cost to you.
      </p>
      <span class="text-[11px] font-medium text-muted shrink-0">© 2026 MapleAisle Canada • mapleaisle.ca</span>
    </div>
  </footer>

{FLOAT_BUTTONS_HTML}
<script type="text/javascript" src="https://s.skimresources.com/js/315575X1804470.skimlinks.js"></script>
</body>
</html>
"""


def build_boxing_week(root: Path | None = None) -> dict:
    """Rebuild boxing-week.html, the homepage rail and the sitemap entry.

    Returns a summary dict: {"deals": int, "changed": [filenames]}.
    """
    if root is None:
        root = Path(__file__).resolve().parent.parent
    payload = json.loads((root / "data" / "products.json").read_text(encoding="utf-8"))
    products = payload["products"]
    overrides = load_overrides(root)
    today_iso = date.today().isoformat()
    # Catalogue order is the tracker's trend ranking; keep it.
    deals = [
        p for p in products if qualifies_as_boxing_week(p, overrides, today_iso)
    ]
    retailer_names = sorted(
        {str(s.get("name", "")).strip() for p in products for s in (p.get("stores") or []) if s.get("name")}
    )
    changed: list[str] = []

    page_html = _page(deals, payload, retailer_names)
    page_path = root / "boxing-week.html"
    if not page_path.exists() or page_path.read_text(encoding="utf-8") != page_html:
        page_path.write_text(page_html, encoding="utf-8")
        changed.append("boxing-week.html")

    index_path = root / "index.html"
    index_html = index_path.read_text(encoding="utf-8")
    rail = _rail(deals, len(products), len(retailer_names))
    if RAIL_START in index_html and RAIL_END in index_html:
        start = index_html.index(RAIL_START)
        end = index_html.index(RAIL_END) + len(RAIL_END)
        new_index = index_html[:start] + rail + index_html[end:]
    elif DISCOVER_ANCHOR in index_html:
        new_index = index_html.replace(
            DISCOVER_ANCHOR, rail + "\n\n    " + DISCOVER_ANCHOR, 1
        )
    else:
        raise ValueError("Could not find the Boxing Week rail anchor in index.html")
    if new_index != index_html:
        index_path.write_text(new_index, encoding="utf-8")
        changed.append("index.html (Boxing Week rail)")

    sitemap_path = root / "sitemap.xml"
    sitemap = sitemap_path.read_text(encoding="utf-8")
    if PAGE_URL not in sitemap:
        entry = (
            "  <url>\n"
            f"    <loc>{PAGE_URL}</loc>\n"
            "    <changefreq>daily</changefreq>\n"
            "    <priority>0.9</priority>\n"
            "  </url>\n"
        )
        sitemap = sitemap.replace("</urlset>", entry + "</urlset>")
        sitemap_path.write_text(sitemap, encoding="utf-8")
        changed.append("sitemap.xml")

    return {"deals": len(deals), "changed": changed}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the Boxing Week deals page and homepage rail from data/products.json"
    )
    parser.add_argument("--root", type=Path, default=None, help="Repo root (default: parent of scripts/)")
    args = parser.parse_args()
    summary = build_boxing_week(args.root)
    print(
        f"Boxing Week page built: {summary['deals']} Boxing Week sale product(s); "
        f"changed: {', '.join(summary['changed']) or 'nothing (already in sync)'}"
    )


if __name__ == "__main__":
    sys.exit(main())
