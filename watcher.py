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


# Statuses where the page couldn't be read this time; they say nothing about stock.
INCONCLUSIVE = {detect.UNKNOWN, detect.BLOCKED, detect.ERROR}


def decide(product, result, prev):
    """Return (new_state_entry, events). The only event is 'stock': a PS5 that
    just became orderable at an acceptable price. Nothing else is ever sent."""
    prev = prev or {}
    if result["status"] in INCONCLUSIVE:
        # Keep the last known verdict, so a page that is briefly unreadable
        # doesn't trigger a duplicate alert once it can be read again.
        alertable = bool(prev.get("alertable"))
    else:
        alertable = is_alertable(product, result)
    events = ["stock"] if alertable and not prev.get("alertable") else []
    entry = {"status": result["status"], "alertable": alertable, "price": result.get("price")}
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
        # Without this, some Playwright calls (content(), title(), ...) can
        # wait forever when a page's renderer freezes; run 1093 hung 25 min.
        context.set_default_timeout(30000)
        context.set_default_navigation_timeout(45000)
        page = context.new_page()
        located = {}  # domain -> was the local delivery address really applied?
        for product in products:
            domain = amazon_domain(product["url"])
            if domain and domain not in located:
                located[domain] = set_amazon_location(page, domain)
            log(f"  .. {product['shop']} - {product['model']}")
            result = fetch_one(page, product)
            if domain and result.get("note", "").startswith("bezorglocatie") and located.get(domain):
                # Amazon dropped the address mid-run: set it once more and re-check.
                located[domain] = set_amazon_location(page, domain)
                result = fetch_one(page, product)
            if domain and result["status"] == detect.BLOCKED:
                # Amazon now and then answers with its robot-check page. Don't
                # try to get around it: just wait a bit and ask once more.
                time.sleep(BLOCKED_RETRY_WAIT)
                result = fetch_one(page, product)
            if domain and not located[domain] and domain in LOCATION_REQUIRED \
                    and result["status"] == detect.OUT_OF_STOCK:
                # With a US address Amazon shows "unavailable" for items it won't
                # export, so "sold out" is not trustworthy here. In-stock still is.
                result = dict(result, status=detect.UNKNOWN, note="bezorglocatie niet ingesteld; " + result.get("note", ""))
            results.append((product, result))
            # Be gentle with Amazon (fewer robot checks); other shops get 1.5s.
            time.sleep(AMAZON_PAUSE if domain else 1.5)
        browser.close()
    return results


AMAZON_PAUSE = float(os.environ.get("AMAZON_PAUSE", "4"))
BLOCKED_RETRY_WAIT = float(os.environ.get("BLOCKED_RETRY_WAIT", "20"))

# Domestic postcode per Amazon store, set through Amazon's normal "deliver to"
# box. GitHub's runners are in the US, so without it Amazon.de/.fr/.es assume a
# US address and hide the buy box ("can't be shipped to your location").
AMAZON_ZIPS = {"amazon.nl": "1012 AB", "amazon.de": "10115", "amazon.fr": "75001", "amazon.es": "28001"}
# Stores whose "unavailable" can't be trusted without a local address (Amazon.nl
# shows NL stock fine without one; its postcode box doesn't open for the runner).
LOCATION_REQUIRED = {"amazon.de", "amazon.fr", "amazon.es"}


def amazon_domain(url):
    for d in AMAZON_ZIPS:
        if f".{d}/" in url:
            return d
    return None


def location_applied(where, zip_code):
    """Amazon's header shows e.g. '10115 Berlin' once the postcode is applied,
    or still 'Verenigde Staten' when it silently ignored the update."""
    digits = zip_code.split(" ")[0]
    return digits in (where or "")


def set_amazon_location(page, domain, attempts=2):
    """Set a domestic delivery postcode via Amazon's normal 'deliver to' box.
    Returns True only when the header afterwards really shows that postcode."""
    zip_code = AMAZON_ZIPS[domain]
    for attempt in range(1, attempts + 1):
        try:
            page.goto(f"https://www.{domain}/", wait_until="domcontentloaded", timeout=40000)
            continue_shopping(page)
            # The cookie banner can appear a moment after load and sits on top of the header.
            try:
                page.click("#sp-cc-accept", timeout=6000)
            except Exception:
                pass
            page.locator("#nav-global-location-popover-link, #glow-ingress-block").first.click(timeout=10000)
            page.wait_for_selector("#GLUXZipUpdateInput:visible, #GLUXZipUpdateInput_0:visible", timeout=10000)
            # The popover loads its content asynchronously; a fill that lands
            # before it's ready is wiped (Amazon then says "enter a valid
            # postcode" and sends nothing). Type into the visible field and
            # check the value really stuck before applying.
            if page.query_selector("#GLUXZipUpdateInput_0"):
                # Amazon.nl: postcode split into digits + letters fields.
                digits, _, letters = zip_code.partition(" ")
                fields = [("#GLUXZipUpdateInput_0", digits), ("#GLUXZipUpdateInput_1", letters)]
            else:
                fields = [("#GLUXZipUpdateInput", zip_code)]
            page.wait_for_timeout(1500)
            for sel, value in fields:
                box = page.locator(f"{sel}:visible").first
                for _ in range(3):
                    box.click(timeout=5000)
                    box.fill("")
                    box.press_sequentially(value, delay=60)
                    if box.input_value() == value:
                        break
                    page.wait_for_timeout(1000)
            typed = " ".join(page.locator(f"{sel}:visible").first.input_value() for sel, _ in fields)
            # Wait for Amazon to actually store the address before reloading;
            # reloading too early is what made it silently stay on the US.
            answer = f"geen address-change antwoord (veld bevatte {typed!r})"
            try:
                with page.expect_response(lambda r: "address-change" in r.url, timeout=15000) as info:
                    page.locator("#GLUXZipUpdate input:visible, #GLUXZipUpdate:visible").first.click(timeout=5000)
                resp = info.value
                try:
                    body = resp.text()[:160].replace("\n", " ")
                except Exception:
                    body = "?"
                answer = f"HTTP {resp.status} {body}"
            except Exception:
                page.wait_for_timeout(3000)
            try:
                err = (page.text_content("#GLUXZipError, .a-alert-content", timeout=1000) or "").strip()[:100]
            except Exception:
                err = ""
            for sel in ("#GLUXConfirmClose", "button[name='glowDoneButton']", ".a-popover-footer .a-button-primary"):
                try:
                    page.click(sel, timeout=2000)
                    break
                except Exception:
                    pass
            page.wait_for_timeout(1500)
            try:
                page.reload(wait_until="domcontentloaded", timeout=40000)
            except Exception:
                # Some stores reload the page themselves right after the update.
                page.wait_for_load_state("domcontentloaded", timeout=20000)
            where = (page.text_content("#glow-ingress-line2", timeout=5000) or "").strip()
            if location_applied(where, zip_code):
                log(f"{domain}: bezorglocatie ingesteld -> {where!r}")
                return True
            log(f"{domain}: poging {attempt}: postcode niet overgenomen (header toont {where!r}; "
                f"amazon antwoord: {answer}; foutmelding: {err!r})")
        except Exception as e:
            try:
                diag = (f"title={page.title()[:50]!r} "
                        f"locatielink={bool(page.query_selector('#nav-global-location-popover-link'))} "
                        f"cookiebanner={bool(page.query_selector('#sp-cc-accept'))}")
            except Exception:
                diag = ""
            log(f"{domain}: poging {attempt}: bezorglocatie instellen mislukt "
                f"({str(e).splitlines()[0][:100]}) {diag}")
    return False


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
    state = {"products": state.get("products", {})}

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
        state["products"][product["id"]] = entry

    known = {p["id"] for p in products}
    state["products"] = {k: v for k, v in state["products"].items() if k in known}
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
