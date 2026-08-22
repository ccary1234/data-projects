"""
Personal Inflation Tracker v2: real-browser (Playwright) price fetch for
the specific Walmart items Clay buys + St. Louis metro gasoline (AAA),
appending daily snapshots to data/personal_inflation.json.

Walmart is fetched with a real Chromium window (their bot wall blocks
plain HTTP clients). A persistent profile at ~/.pw-walmart keeps any
"robot check" clearance between runs. AAA is a simple HTTP fetch.
"""

import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

from curl_cffi import requests as creq
from playwright.sync_api import sync_playwright

OUT = Path(__file__).parent / "data" / "personal_inflation.json"
PROFILE_DIR = Path.home() / ".pw-walmart"

ITEMS = [
    ("dude_wipes", "Dude Wipes (240ct)", "https://www.walmart.com/ip/DUDE-Wipes-Flushable-Wipes-XL-Wet-Wipes-for-at-Home-Use-Mint-Chill-48-Count-5-Pack/217103338"),
    ("ground_beef", "Organic Ground Beef 93/7 (1lb)", "https://www.walmart.com/ip/Marketside-Organic-Grass-Fed-Ground-Beef-93-Lean-7-Fat-1-lb/133893542"),
    ("olive_oil", "Mina Olive Oil (16.9oz)", "https://www.walmart.com/ip/Mina-Moraccan-Single-Origin-Extra-Virgin-Olive-Oil-16-9-fl-oz/389245941"),
    ("medjool_dates", "Medjool Dates (16oz)", "https://www.walmart.com/ip/Sun-Dried-Jumbo-Medjool-Dates-No-Sugar-Added-16ozby-Nut-Cravings/1879532005"),
    ("whey_protein", "Ascent Whey Protein (2lb)", "https://www.walmart.com/ip/Ascent-Native-Fuel-Whey-Protein-Powder-Vanilla-Bean-2-lbs/619943966"),
    ("blueberries", "Jumbo Blueberries (9.8oz)", "https://www.walmart.com/ip/Fresh-Jumbo-Blueberries-9-8-oz-Container/5474918527"),
]

GAS_URL = "https://gasprices.aaa.com/?state=MO"

PRICE_PATTERNS = [
    r'"currentPrice"\s*:\s*\{\s*"price"\s*:\s*([0-9]+\.?[0-9]*)',
    r'itemprop="price"[^>]*content="\$?([0-9]+\.?[0-9]*)"',
    r'itemprop="price"[^>]*>\s*\$?([0-9]+\.[0-9]{2})',
    r'"price"\s*:\s*([0-9]+\.?[0-9]*)\s*,\s*"priceCurrency"',
    r'"priceCurrency"\s*:\s*"USD"\s*,\s*"price"\s*:\s*"?([0-9]+\.?[0-9]*)',
    r'[Cc]urrent price is\s*\$([0-9]+\.?[0-9]*)',
    r'"priceString"\s*:\s*"\$([0-9]+\.[0-9]{2})"',
]


def extract_price(html: str):
    for pat in PRICE_PATTERNS:
        m = re.search(pat, html)
        if m:
            try:
                v = float(m.group(1))
            except ValueError:
                continue
            if 0.2 <= v <= 500:
                return v
    return None


def fetch_walmart_items():
    results = {}
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1280, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for key, label, url in ITEMS:
            try:
                page.goto(url, timeout=60000, wait_until="domcontentloaded")
                page.wait_for_timeout(4000)  # let price hydrate
                html = page.content()
                if "Robot or human" in html:
                    print(f"  {label}: BLOCKED by robot check - clear it in the window, waiting 30s...")
                    page.wait_for_timeout(30000)
                    html = page.content()
                price = extract_price(html)
                if price is None:
                    raise RuntimeError("price not found in rendered page")
                results[key] = (label, price)
                print(f"  {label}: ${price}")
            except Exception as exc:
                print(f"  {label}: FAILED ({exc})")
            time.sleep(2)
        ctx.close()
    return results


def fetch_stl_gas():
    r = creq.Session(impersonate="chrome").get(GAS_URL, timeout=45)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    text = re.sub(r"<[^>]+>", " ", r.text or "")
    idx = text.find("St. Louis")
    if idx == -1:
        idx = text.find("St Louis")
    if idx == -1:
        raise RuntimeError("St. Louis not found on AAA page")
    window = text[idx: idx + 1500]
    m = re.search(r"\$([0-9]+\.[0-9]{2,3})", window)
    if not m:
        raise RuntimeError("no price near St. Louis on AAA page")
    return float(m.group(1))


def main() -> int:
    today = dt.date.today().isoformat()
    existing = json.loads(OUT.read_text()) if OUT.exists() else {"items": []}
    by_key = {i["key"]: i for i in existing["items"]}

    results = []
    walmart = fetch_walmart_items()
    for key, (label, price) in walmart.items():
        results.append((key, label, price))

    try:
        gas = fetch_stl_gas()
        results.append(("stl_gas", "Gasoline - STL Metro (gal)", gas))
        print(f"  Gasoline STL: ${gas}")
    except Exception as exc:
        print(f"  Gasoline STL: FAILED ({exc})")

    if not results:
        print("ERROR: nothing fetched; not writing.")
        return 1

    for key, label, price in results:
        item = by_key.setdefault(key, {"key": key, "label": label, "points": []})
        item["label"] = label
        item["points"] = [p for p in item["points"] if p["date"] != today]
        item["points"].append({"date": today, "value": round(price, 2)})
        item["points"].sort(key=lambda p: p["date"])

    existing["items"] = list(by_key.values())
    existing["updated"] = today
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(existing, indent=1))
    print(f"Wrote {len(results)} prices for {today} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
