#!/usr/bin/env python3
"""Regenerate the SEO JSON-LD ItemList in index.html from data/products.json.

The homepage carries a schema.org @graph with a WebSite node and an ItemList
node listing the product catalog. The ItemList was originally written by hand
for the first 16 products and went stale when the catalog grew to 55. This
script rebuilds ONLY the ItemList's itemListElement array from the current
products.json, using a string-aware bracket scan so everything else in
index.html — including the WebSite node — stays byte-identical.

Idempotent: if the generated array already matches what is in index.html,
the file is left untouched and the function returns False.

Usage:
    python3 scripts/update_structured_data.py [--root /path/to/repo]

Also imported by scripts/fetch_trends.py, which calls
update_structured_data() at the end of every run that writes products.json,
so the structured data can never drift from the catalog again.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SITE_BASE = "https://mapleaisle.ca/"
SCRIPT_RE = re.compile(
    r'<script type="application/ld\+json">\s*\n(.*?)\n\s*</script>',
    re.DOTALL,
)


def _product_entry(position: int, product: dict) -> dict:
    image = str(product.get("image", ""))
    if image and not image.startswith("http"):
        image = SITE_BASE + image.lstrip("/")
    offers_url = ""
    stores = product.get("stores") or []
    if stores:
        offers_url = str(stores[0].get("url", ""))
    item = {
        "@type": "Product",
        "name": product["name"],
        "brand": {"@type": "Brand", "name": product["brand"]},
        "image": image,
    }
    # Real per-product description written for the site's detail view
    # (data/products.json, added Dec 28). Google Merchant listings flags a
    # missing "description"; emit it whenever the catalog carries one.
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
    return {
        "@type": "ListItem",
        "position": position,
        "item": item,
    }


def _find_matching_bracket(text: str, start: int) -> int:
    """Return the index just past the ']' matching the '[' at text[start]."""
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i + 1
    raise ValueError("Unbalanced brackets in JSON-LD block")


def update_structured_data(root: Path | None = None) -> bool:
    """Sync the ItemList in <root>/index.html with <root>/data/products.json.

    Returns True if index.html was rewritten, False if it was already in sync.
    """
    if root is None:
        root = Path(__file__).resolve().parent.parent
    index_path = root / "index.html"
    data_path = root / "data" / "products.json"

    html = index_path.read_text(encoding="utf-8")
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    products = payload["products"]
    entries = [_product_entry(i + 1, p) for i, p in enumerate(products)]

    # Locate the ld+json block that carries the ItemList node.
    target = None
    for match in SCRIPT_RE.finditer(html):
        try:
            graph = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        nodes = graph.get("@graph", []) if isinstance(graph, dict) else []
        if any(isinstance(n, dict) and n.get("@type") == "ItemList" for n in nodes):
            target = match
            break
    if target is None:
        raise ValueError("No JSON-LD block with an ItemList node found in index.html")

    block = target.group(1)
    key_at = block.index('"itemListElement"')
    array_start = block.index("[", key_at)
    array_end = _find_matching_bracket(block, array_start)

    # The array value sits under a key indented by 6 spaces; re-indent the
    # freshly generated array to match the file's existing layout.
    array_text = json.dumps(entries, indent=2, ensure_ascii=False)
    array_text = array_text.replace("\n", "\n" + " " * 6)

    if block[array_start:array_end] == array_text:
        return False

    new_block = block[:array_start] + array_text + block[array_end:]
    new_html = html[: target.start(1)] + new_block + html[target.end(1) :]
    index_path.write_text(new_html, encoding="utf-8")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Regenerate the JSON-LD ItemList in index.html from data/products.json"
    )
    parser.add_argument("--root", type=Path, default=None, help="Repo root (default: parent of scripts/)")
    args = parser.parse_args()
    changed = update_structured_data(args.root)
    root = args.root or Path(__file__).resolve().parent.parent
    count = len(json.loads((root / "data" / "products.json").read_text(encoding="utf-8"))["products"])
    print(f"ItemList {'updated' if changed else 'already in sync'}: {count} products")


if __name__ == "__main__":
    sys.exit(main())
