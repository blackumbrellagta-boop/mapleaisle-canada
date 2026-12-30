#!/usr/bin/env python3
"""Generate the Winter deals page and the homepage Winter rail.

Winter products are the ones tagged ``"season": "winter"`` in
data/products.json (a data-driven tag carried by the product itself, so the
daily refresh and the price scanner keep it without any code change here).

Honesty rule — identical to the Boxing Week page: a winter product is
presented as a DEAL only when MapleAisle's own tracked price history shows
a genuine deal (see build_boxing_week.qualifies_as_deal). Every other
winter product is listed as a tracked winter essential with its real
current tracked price and tracked history — never with an invented "was"
price, discount percentage, sale end date or stock claim.

Outputs:
  * winter.html  — the dedicated winter page (SEO + OG + JSON-LD).
  * index.html   — the Winter rail between the WINTER-RAIL markers
                   (inserted on first run, replaced after).
  * sitemap.xml  — gains the winter.html entry if missing.

Idempotent. Also imported by scripts/fetch_trends.py, which calls
build_winter() after every run that writes products.json, in the same
guarded way as build_boxing_week(), so the page can never drift from the
tracked data.

Usage:
    python3 scripts/build_winter.py [--root /path/to/repo]
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_boxing_week import (  # noqa: E402
    _deal_card,
    _product_jsonld,
    deal_facts,
    qualifies_as_deal,
)

SITE_BASE = "https://mapleaisle.ca/"
PAGE_URL = "https://mapleaisle.ca/winter.html"
RAIL_START = "<!-- WINTER-RAIL:START -->"
RAIL_END = "<!-- WINTER-RAIL:END -->"
BOXING_RAIL_END = "<!-- BOXING-WEEK-RAIL:END -->"
DISCOVER_ANCHOR = "<!-- ==================== DISCOVER VIEW ==================== -->"

PAGE_TITLE = (
    "Winter Deals Canada — Winter Essentials & Cold Weather Deals, "
    "Price-Tracked | MapleAisle Canada"
)
PAGE_DESCRIPTION = (
    "Winter deals in Canada, verified by daily price tracking: winter "
    "essentials and cold weather deals — space heaters, heated blankets, "
    "humidifiers, smart thermostats and more — with real tracked prices in "
    "CAD and direct links to Canadian retailers. MapleAisle Canada tracks "
    "prices and links out to retailers; it does not sell the products."
)


def is_winter(product: dict) -> bool:
    return str(product.get("season", "")).strip().lower() == "winter"


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _tracked_card(product: dict) -> str:
    """Card for a winter essential that is NOT (yet) a tracked deal."""
    name = html.escape(str(product["name"]))
    brand = html.escape(str(product.get("brand", "")))
    category = html.escape(str(product.get("category", "")))
    image = html.escape(str(product.get("image", "")), quote=True)
    price = float(product["price"])
    lowest = product.get("lowestPrice30d")
    low_date = str(product.get("lowestPrice30dDate", ""))
    days = product.get("priceHistoryDays")
    points = len(product.get("priceHistory") or [])
    facts = []
    if lowest is not None:
        low_line = f"Lowest tracked {_money(float(lowest))}"
        if low_date:
            low_line += f" ({html.escape(low_date)})"
        facts.append(low_line)
    if days:
        facts.append(f"tracked for {days} day{'s' if days != 1 else ''}")
    if points:
        facts.append(f"{points} price record{'s' if points != 1 else ''}")
    facts_line = ""
    if facts:
        facts_line = (
            '<p class="text-xs text-muted">' + " · ".join(facts)
            + ". Prices are tracked daily; the retailer’s site shows the final price.</p>"
        )
    store_links = []
    for store in product.get("stores") or []:
        sname = html.escape(str(store.get("name", "")))
        surl = html.escape(str(store.get("url", "")), quote=True)
        store_links.append(
            f'<a href="{surl}" target="_blank" rel="noopener noreferrer" '
            f'class="inline-flex items-center px-3 py-2 rounded-lg border '
            f'border-borderline bg-white text-[13px] font-semibold text-ink '
            f'hover:border-maple hover:text-maple chip-transition">'
            f"View at {sname}</a>"
        )
    return f"""      <article class="bg-white border border-borderline rounded-2xl overflow-hidden card-lift flex flex-col">
        <div class="relative h-44 bg-white flex items-center justify-center border-b border-borderline/70 overflow-hidden">
          <img src="{image}" alt="{name}" class="max-h-full max-w-full object-contain" loading="lazy" />
        </div>
        <div class="p-4 flex flex-col gap-2 flex-1">
          <div class="flex items-center gap-2 flex-wrap">
            <span class="text-[11px] font-bold uppercase tracking-wider text-maple">{brand}</span>
            <span class="text-[11px] font-medium text-muted">{category}</span>
          </div>
          <h3 class="font-bold text-[15px] leading-snug text-ink">{name}</h3>
          <div class="flex items-end gap-2 flex-wrap mt-1">
            <span class="text-2xl font-extrabold text-ink tabular">{_money(price)}</span>
            <span class="text-xs font-semibold text-muted">tracked price</span>
          </div>
          {facts_line}
          <div class="flex flex-wrap gap-2 mt-auto pt-2">
            {''.join(store_links)}
          </div>
        </div>
      </article>"""


def _rail(winter: list[dict], deals: list[dict], retailer_count: int) -> str:
    top = sorted(winter, key=lambda p: float(p.get("trendScore") or 0), reverse=True)[:3]
    cards = []
    for product in top:
        name = html.escape(str(product["name"]))
        image = html.escape(str(product.get("image", "")), quote=True)
        price = _money(float(product["price"]))
        cards.append(
            f'<a href="winter.html" class="flex items-center gap-3 bg-white '
            f'rounded-xl px-3 py-2.5 shadow-sm hover:shadow chip-transition min-w-[240px]">'
            f'<img src="{image}" alt="{name}" class="w-11 h-11 object-contain shrink-0" loading="lazy" />'
            f'<span class="min-w-0"><span class="block text-[13px] font-semibold text-ink truncate">{name}</span>'
            f'<span class="block text-[13px] text-muted tabular">{price} tracked</span></span></a>'
        )
    if deals:
        headline = f"{len(deals)} winter price drop{'s' if len(deals) != 1 else ''} tracked right now"
        sub = "Real drops from our daily price tracking on winter essentials — no retailer “was” prices, ever."
    else:
        headline = "See the tracked winter essentials →"
        sub = (
            f"We are tracking {len(winter)} winter essentials across {retailer_count} "
            "Canadian retailers. The moment a tracked winter price genuinely drops, "
            "it is flagged on the Winter page."
        )
    cards_html = ""
    if cards:
        cards_html = (
            '<div class="flex gap-3 overflow-x-auto no-scrollbar pb-1 mt-3">'
            + "".join(cards)
            + "</div>"
        )
    return f"""{RAIL_START}
    <section aria-label="Winter deals" class="relative overflow-hidden rounded-2xl mb-6 shadow-lg" style="background: linear-gradient(100deg, #0F2B46 0%, #155E86 55%, #1D7FA8 100%); box-shadow: 0 12px 28px -10px rgba(21,94,134,.45);">
      <div class="relative px-5 sm:px-7 py-5">
        <div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          <div>
            <h2 class="text-white text-xl sm:text-2xl font-extrabold tracking-wide" style="text-shadow: 0 1px 2px rgba(0,0,0,.25);">Winter Deals — Canada</h2>
            <p class="text-white/90 text-sm mt-1 max-w-2xl">{html.escape(sub)}</p>
          </div>
          <a href="winter.html" class="inline-flex items-center px-4 py-2.5 rounded-full bg-white text-sm font-extrabold shadow-sm shrink-0" style="color:#155E86;">{html.escape(headline)}</a>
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


def _page(winter: list[dict], deals: list[dict], payload: dict, retailer_names: list[str]) -> str:
    tracked_count = len(payload.get("products") or [])
    updated_label = html.escape(str(payload.get("last_updated_label", "")))
    retailers = ", ".join(html.escape(n) for n in retailer_names)
    essentials = [p for p in winter if p not in deals]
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
    if winter:
        graph.append(
            {
                "@type": "ItemList",
                "name": "Winter Essentials in Canada — Tracked Prices",
                "itemListElement": [
                    _product_jsonld(i + 1, p) for i, p in enumerate(winter)
                ],
            }
        )
    jsonld = json.dumps({"@context": "https://schema.org", "@graph": graph}, indent=2, ensure_ascii=False)

    if deals:
        deals_block = f"""<section class="mb-8">
      <h2 class="font-extrabold text-xl text-ink mb-2">Winter deals — genuine tracked price drops</h2>
      <p class="text-sm text-muted mb-5">Showing {len(deals)} winter product{'s' if len(deals) != 1 else ''} whose tracked price has genuinely dropped or reached its lowest tracked price.</p>
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5">
{chr(10).join(_deal_card(p) for p in deals)}
      </div>
    </section>"""
    else:
        deals_block = f"""<div class="bg-white border border-borderline rounded-2xl p-8 text-center mb-8">
        <h2 class="font-bold text-lg text-ink mb-2">No tracked winter price drops yet — and we won’t fake any</h2>
        <p class="text-sm text-muted max-w-2xl mx-auto">Our price tracking began on Dec 28, 2026. So far, the winter essentials we track are holding at the first prices we recorded, so nothing has earned a “deal” label yet. This page rebuilds itself automatically: the moment a tracked winter price genuinely falls at any retailer we follow, that product appears here as a deal, with its real tracked history. Until then, every winter essential below shows its real tracked price.</p>
      </div>"""

    essentials_block = ""
    if essentials:
        essentials_block = f"""<section>
      <h2 class="font-extrabold text-xl text-ink mb-2">Winter essentials, tracked daily</h2>
      <p class="text-sm text-muted mb-5">{len(essentials)} winter essential{'s' if len(essentials) != 1 else ''} with real tracked prices — part of {tracked_count} products tracked daily across Canadian retailers.</p>
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5">
{chr(10).join(_tracked_card(p) for p in essentials)}
      </div>
    </section>"""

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
        <a href="boxing-week.html" class="px-3.5 py-2 rounded-full text-sm font-semibold text-muted hover:text-ink chip-transition">Boxing Week Deals</a>
        <a href="winter.html" class="px-3.5 py-2 rounded-full text-sm font-semibold bg-maplesoft text-maple">Winter Deals</a>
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
    <div class="relative overflow-hidden rounded-2xl mb-6 shadow-lg" style="background: linear-gradient(100deg, #0F2B46 0%, #155E86 55%, #1D7FA8 100%); box-shadow: 0 12px 28px -10px rgba(21,94,134,.45);">
      <div class="relative px-5 sm:px-7 py-6">
        <h1 class="text-white text-2xl sm:text-4xl font-extrabold tracking-wide" style="text-shadow: 0 1px 2px rgba(0,0,0,.25);">Winter Deals in Canada</h1>
        <p class="text-white/95 text-sm sm:text-base mt-2 max-w-3xl">Winter essentials and cold weather deals for a Canadian winter, checked against real tracked prices. MapleAisle Canada tracks these products every day at Canadian retailers — {retailers} — and a product is only called a deal here when our own tracking shows its price has genuinely dropped or reached its lowest tracked price. Prices in CAD. Tracking data as of {updated_label}.</p>
      </div>
    </div>

    <section class="bg-white border border-borderline rounded-2xl p-5 sm:p-6 mb-6">
      <h2 class="font-bold text-base text-ink mb-2">How a winter deal earns its place here</h2>
      <p class="text-sm text-muted leading-relaxed">MapleAisle Canada does not sell these products. We record the price of every winter essential we track, every day, and this page is built only from that record: a product is presented as a deal when its current tracked price is below a price we previously recorded for it. Everything else is listed with its real tracked price and its tracked history, so you can see exactly what it costs today and where it has been. The buttons on each card take you to the retailer, where the final price and availability are confirmed.</p>
    </section>

    {deals_block}
    {essentials_block}

    <section class="mt-8 bg-white border border-borderline rounded-2xl p-5 sm:p-6">
      <h2 class="font-bold text-base text-ink mb-2">Cold weather deals, tracked all winter</h2>
      <p class="text-sm text-muted leading-relaxed">Canadian winters run long, and retailers move prices on heaters, heated bedding, humidifiers and snow gear all season. Our tracker keeps watching through the whole winter — when a price drops, this page is where it shows up, with the tracked history to prove it. Looking for everything that is trending right now, deal or not? Browse the full daily list on the <a href="index.html" class="font-semibold text-emeraldca hover:underline">MapleAisle Canada homepage</a>, or see the <a href="boxing-week.html" class="font-semibold text-emeraldca hover:underline">Boxing Week deals page</a>.</p>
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


def build_winter(root: Path | None = None) -> dict:
    """Rebuild winter.html, the homepage Winter rail and the sitemap entry.

    Returns a summary dict: {"winter": int, "deals": int, "changed": [...]}.
    """
    if root is None:
        root = Path(__file__).resolve().parent.parent
    payload = json.loads((root / "data" / "products.json").read_text(encoding="utf-8"))
    products = payload["products"]
    winter = [p for p in products if is_winter(p)]
    deals = [p for p in winter if qualifies_as_deal(p)]
    deals.sort(key=lambda p: deal_facts(p)["savings"], reverse=True)
    retailer_names = sorted(
        {str(s.get("name", "")).strip() for p in products for s in (p.get("stores") or []) if s.get("name")}
    )
    changed: list[str] = []

    page_html = _page(winter, deals, payload, retailer_names)
    page_path = root / "winter.html"
    if not page_path.exists() or page_path.read_text(encoding="utf-8") != page_html:
        page_path.write_text(page_html, encoding="utf-8")
        changed.append("winter.html")

    index_path = root / "index.html"
    index_html = index_path.read_text(encoding="utf-8")
    rail = _rail(winter, deals, len(retailer_names))
    if RAIL_START in index_html and RAIL_END in index_html:
        start = index_html.index(RAIL_START)
        end = index_html.index(RAIL_END) + len(RAIL_END)
        new_index = index_html[:start] + rail + index_html[end:]
    elif BOXING_RAIL_END in index_html:
        at = index_html.index(BOXING_RAIL_END) + len(BOXING_RAIL_END)
        new_index = index_html[:at] + "\n\n    " + rail + index_html[at:]
    elif DISCOVER_ANCHOR in index_html:
        new_index = index_html.replace(
            DISCOVER_ANCHOR, rail + "\n\n    " + DISCOVER_ANCHOR, 1
        )
    else:
        raise ValueError("Could not find the Winter rail anchor in index.html")
    if new_index != index_html:
        index_path.write_text(new_index, encoding="utf-8")
        changed.append("index.html (Winter rail)")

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

    return {"winter": len(winter), "deals": len(deals), "changed": changed}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the Winter deals page and homepage rail from data/products.json"
    )
    parser.add_argument("--root", type=Path, default=None, help="Repo root (default: parent of scripts/)")
    args = parser.parse_args()
    summary = build_winter(args.root)
    print(
        f"Winter page built: {summary['winter']} winter product(s), "
        f"{summary['deals']} qualifying deal(s); "
        f"changed: {', '.join(summary['changed']) or 'nothing (already in sync)'}"
    )


if __name__ == "__main__":
    sys.exit(main())
