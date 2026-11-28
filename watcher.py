#!/usr/bin/env python3
"""
PS5 stock watcher: loads every product page in products.json with a real
(headless) browser, decides per page whether a PS5 can be ordered right
now (see detect.py), and sends an alert the moment that flips from "no"
to "yes" at an acceptable price.

Alerts are push notifications via ntfy.sh (topic in NTFY_TOPIC), the same
as the Malaga ticket watcher.
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

import detect

ROOT = Path(__file__).parent
PRODUCTS_FILE = Path(os.environ.get("PRODUCTS_FILE", ROOT / "products.json"))
STATE_FILE = Path(os.environ.get("STATE_FILE", ROOT / "state.json"))
NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
AMS = ZoneInfo("Europe/Amsterdam")

# Consecutive blocked/unknown checks for one page before a "needs attention"
# notice is sent (at a 10-minute cadence 12 = ~2 hours).
HEALTH_THRESHOLD = int(os.environ.get("HEALTH_THRESHOLD", "12"))
HEARTBEAT_HOUR = int(os.environ.get("HEARTBEAT_HOUR", "9"))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def log(msg):
    print(msg, flush=True)


# --------------------------------------------------------------------------- alerts

def skip_reason(product, result):
    """Why an orderable offer is NOT worth an alert, or None if it is."""
    max_price = product.get("max_price")
    price = result.get("price")
    if max_price and price and price > max_price:
        return f"te duur (max €{max_price})"
    if "amazon." in product.get("url", "") and result.get("sold_by_amazon") is not True:
        return f"niet verkocht door Amazon zelf (verkoper: {result.get('seller') or 'onbekend'})"
    return None


def is_alertable(product, result):
    """Orderable at an acceptable price (unknown price counts as acceptable);
    on Amazon only when Amazon itself is the seller."""
    return result["status"] in detect.ORDERABLE and skip_reason(product, result) is None


def decide(product, result, prev):
    """Return (new_state_entry, events) for one product. events: list of 'stock'|'health'."""
    prev = prev or {}
    events = []
    alertable = is_alertable(product, result)
    if alertable and not prev.get("alertable"):
        events.append("stock")

    unhealthy = result["status"] in (detect.BLOCKED, detect.ERROR) or (
        result["status"] == detect.UNKNOWN and not product.get("queue_only"))
    # Capped so a permanently blocked page stops changing state.json every run.
    streak = min(prev.get("fail_streak", 0) + 1, HEALTH_THRESHOLD + 1) if unhealthy else 0
    if streak == HEALTH_THRESHOLD:
        events.append("health")

    entry = {
        "status": result["status"],
        "alertable": alertable,
        "price": result.get("price"),
        "fail_streak": streak,
    }
    return entry, events


def ntfy(title, message, priority=3, click=None, tags=None):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        log("  (NTFY_TOPIC niet gezet, push overgeslagen)")
        return
    body = {"topic": topic, "title": title, "message": message, "priority": priority}
    if click:
        body["click"] = click
    if tags:
        body["tags"] = tags
    try:
        r = requests.post(NTFY_SERVER + "/", json=body, timeout=15)
        log(f"  ntfy -> HTTP {r.status_code}")
    except Exception as e:
        log(f"  WARNING ntfy mislukt: {e}")


def stock_alert(product, result):
    price = f"€{result['price']:.2f}".replace(".", ",") if result.get("price") else "prijs onbekend"
    if result["status"] == detect.QUEUE:
        title = f"PS5: wachtrij open bij {product['shop']}!"
        text = (f"{product['shop']} heeft een wachtrij (Queue-it) actief: dat betekent bijna altijd "
                f"een nieuwe PS5-drop. Ga nu naar de site en blijf in de rij staan.\n{product['url']}")
    else:
        sure = "" if result["status"] == detect.IN_STOCK else " (waarschijnlijk, check zelf)"
        title = f"PS5 op voorraad{sure}: {product['model']} bij {product['shop']}"
        seller = f"\nVerkoper: {result['seller']}" if result.get("seller") else ""
        text = f"{product['model']} - {product['shop']} - {price}{seller}\nNu bestellen: {product['url']}"
    log(f"  ALERT: {title}")

    ntfy(title, text, priority=5, click=product["url"], tags=["video_game", "rotating_light"])


def health_alert(product, result):
    ntfy(f"PS5-watcher: {product['shop']} niet te controleren",
         f"{product['model']} bij {product['shop']} kon {HEALTH_THRESHOLD}x achter elkaar niet "
         f"gelezen worden ({result['status']}: {result.get('note')}). Mogelijk blokkeert de site "
         f"de checker of is de URL veranderd. Andere winkels worden gewoon verder gecontroleerd.\n"
         f"{product['url']}", priority=2, tags=["warning"])


def maybe_heartbeat(state, results):
    now = datetime.now(AMS)
    today = now.date().isoformat()
    if now.hour < HEARTBEAT_HOUR or state.get("last_heartbeat") == today:
        return
    state["last_heartbeat"] = today
    counts = {}
    for _, r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    summary = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
    ntfy("PS5-watcher draait nog", f"Dagelijkse check-in. {len(results)} pagina's gecontroleerd ({summary}).",
         priority=1, tags=["heavy_check_mark"])


# --------------------------------------------------------------------------- fetching

def fetch_all(products):
    from playwright.sync_api import sync_playwright

    results = []
    with sync_playwright() as p:
        exe = os.environ.get("CHROMIUM_PATH")  # only for local testing with a pre-installed browser
        browser = p.chromium.launch(headless=True, **({"executable_path": exe} if exe else {}))
        context = browser.new_context(user_agent=UA, locale="nl-NL", timezone_id="Europe/Amsterdam",
                                      viewport={"width": 1400, "height": 1000},
                                      extra_http_headers={"Accept-Language": "nl-NL,nl;q=0.9,en;q=0.8"})
        page = context.new_page()
        located = set()
        for product in products:
            domain = amazon_domain(product["url"])
            if domain and domain not in located:
                located.add(domain)
                set_amazon_location(page, domain)
            results.append((product, fetch_one(page, product)))
            time.sleep(1.5)
        browser.close()
    return results


# Domestic postcode per Amazon store, set through Amazon's normal "deliver to"
# box. GitHub's runners are in the US, so without it Amazon.de/.fr/.es assume a
# US address and hide the buy box ("can't be shipped to your location").
AMAZON_ZIPS = {"amazon.nl": "1012 AB", "amazon.de": "10115", "amazon.fr": "75001", "amazon.es": "28001"}


def amazon_domain(url):
    for d in AMAZON_ZIPS:
        if f".{d}/" in url:
            return d
    return None


def set_amazon_location(page, domain):
    try:
        page.goto(f"https://www.{domain}/", wait_until="domcontentloaded", timeout=40000)
        continue_shopping(page)
        # The cookie banner can appear a moment after load and sits on top of the header.
        try:
            page.click("#sp-cc-accept", timeout=6000)
        except Exception:
            pass
        page.locator("#nav-global-location-popover-link, #glow-ingress-block").first.click(timeout=10000)
        page.wait_for_selector("#GLUXZipUpdateInput, #GLUXZipUpdateInput_0", timeout=10000)
        zip_code = AMAZON_ZIPS[domain]
        if page.query_selector("#GLUXZipUpdateInput_0"):
            # Amazon.nl: postcode split into digits + letters fields.
            digits, _, letters = zip_code.partition(" ")
            page.fill("#GLUXZipUpdateInput_0", digits)
            page.fill("#GLUXZipUpdateInput_1", letters)
        else:
            page.fill("#GLUXZipUpdateInput", zip_code)
        page.click("#GLUXZipUpdate", timeout=5000)
        page.wait_for_timeout(2500)
        try:
            page.reload(wait_until="domcontentloaded", timeout=40000)
        except Exception:
            # Some stores reload the page themselves right after the update.
            page.wait_for_load_state("domcontentloaded", timeout=20000)
        where = (page.text_content("#glow-ingress-line2", timeout=5000) or "").strip()
        log(f"{domain}: bezorglocatie ingesteld -> {where!r}")
    except Exception as e:
        try:
            diag = (f"title={page.title()[:50]!r} "
                    f"locatielink={bool(page.query_selector('#nav-global-location-popover-link'))} "
                    f"cookiebanner={bool(page.query_selector('#sp-cc-accept'))}")
        except Exception:
            diag = ""
        log(f"WARNING {domain}: bezorglocatie instellen mislukt ({str(e).splitlines()[0][:100]}) {diag}")


def continue_shopping(page):
    """Amazon sometimes shows a plain 'Continue shopping' interstitial page
    (no puzzle, just a button) before the real page."""
    if "validatecaptcha" not in page.content().lower():
        return False
    btn = page.query_selector("form[action*='validateCaptcha'] button, form[action*='validateCaptcha'] input[type=submit]")
    if not btn:
        return False
    btn.click()
    page.wait_for_load_state("domcontentloaded", timeout=20000)
    page.wait_for_timeout(2000)
    return True


def fetch_one(page, product):
    try:
        resp = page.goto(product["url"], wait_until="domcontentloaded", timeout=40000)
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        html = page.content()
        status = resp.status if resp else 0

        # Amazon's soft bot check: a "Doorgaan met winkelen / Continue shopping" button.
        if "amazon." in page.url and continue_shopping(page):
            html = page.content()
            status = 200

        result = detect.analyze(html, page.url, status, product)
        if result["status"] == detect.UNKNOWN and not product.get("queue_only"):
            result["note"] += f" | title={page.title()[:60]!r} len={len(html)}"
        return result
    except Exception as e:
        return {"status": detect.ERROR, "price": None, "seller": "", "note": str(e)[:150]}


# --------------------------------------------------------------------------- main

def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def main():
    products = [p for p in load_json(PRODUCTS_FILE, {}).get("products", []) if p.get("enabled", True)]
    state = load_json(STATE_FILE, {})
    state.setdefault("products", {})

    if "--test-alert" in sys.argv:
        stock_alert({"shop": "Testwinkel", "model": "PS5 (TEST)", "url": "https://ntfy.sh"},
                    {"status": detect.IN_STOCK, "price": 599.99, "seller": "test"})
        return

    log(f"{datetime.now(AMS):%Y-%m-%d %H:%M} - {len(products)} pagina's controleren")
    results = fetch_all(products)

    for product, result in results:
        price = f"€{result['price']:.2f}" if result.get("price") else "-"
        log(f"  {result['status']:<13} {price:>9}  {product['shop']:<19} {product['model']:<32} {result.get('note', '')}")
        entry, events = decide(product, result, state["products"].get(product["id"]))
        if result["status"] in detect.ORDERABLE and not entry["alertable"]:
            log(f"    -> {skip_reason(product, result)}, geen melding")
        if "stock" in events:
            stock_alert(product, result)
        if "health" in events:
            health_alert(product, result)
        state["products"][product["id"]] = entry

    known = {p["id"] for p in products}
    state["products"] = {k: v for k, v in state["products"].items() if k in known}
    maybe_heartbeat(state, results)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
