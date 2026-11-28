#!/usr/bin/env python3
"""
PS5 stock watcher: loads every product page in products.json with a real
(headless) browser, decides per page whether a PS5 can be ordered right
now (see detect.py), and sends an alert the moment that flips from "no"
to "yes" at an acceptable price.

Alert channels (any combination; configured with environment variables /
GitHub secrets):
  NTFY_TOPIC                       push notification via ntfy.sh (same as the Malaga watcher)
  NOTIFY_EMAIL                     e-mail; via SMTP_* if those are set, otherwise ntfy.sh's e-mail relay
  SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD   optional own mail server (e.g. Gmail app password)
  WHATSAPP_PHONE, CALLMEBOT_APIKEY WhatsApp via CallMeBot (free)

Only stock alerts go to e-mail/WhatsApp; status/heartbeat messages stay on ntfy.
"""
import json
import os
import smtplib
import sys
import time
from datetime import datetime, timezone
from email.mime.text import MIMEText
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

def is_alertable(product, result):
    """Orderable at an acceptable price (unknown price counts as acceptable)."""
    if result["status"] not in detect.ORDERABLE:
        return False
    max_price = product.get("max_price")
    price = result.get("price")
    return not (max_price and price and price > max_price)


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


def ntfy(title, message, priority=3, click=None, tags=None, email=None):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        log("  (NTFY_TOPIC niet gezet, push overgeslagen)")
        return
    body = {"topic": topic, "title": title, "message": message, "priority": priority}
    if click:
        body["click"] = click
    if tags:
        body["tags"] = tags
    if email:
        body["email"] = email
    try:
        r = requests.post(NTFY_SERVER + "/", json=body, timeout=15)
        log(f"  ntfy -> HTTP {r.status_code}")
    except Exception as e:
        log(f"  WARNING ntfy mislukt: {e}")


def send_email(subject, text):
    to = os.environ.get("NOTIFY_EMAIL")
    host = os.environ.get("SMTP_HOST")
    if not (to and host):
        return False
    msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = os.environ.get("SMTP_USER", to)
    msg["To"] = to
    try:
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
            s.starttls()
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
        log("  e-mail (SMTP) verstuurd")
        return True
    except Exception as e:
        log(f"  WARNING e-mail via SMTP mislukt: {e}")
        return False


def send_whatsapp(text):
    phone, key = os.environ.get("WHATSAPP_PHONE"), os.environ.get("CALLMEBOT_APIKEY")
    if not (phone and key):
        return
    try:
        r = requests.get("https://api.callmebot.com/whatsapp.php",
                         params={"phone": phone, "text": text, "apikey": key}, timeout=20)
        log(f"  WhatsApp (CallMeBot) -> HTTP {r.status_code}")
    except Exception as e:
        log(f"  WARNING WhatsApp mislukt: {e}")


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

    email = os.environ.get("NOTIFY_EMAIL")
    smtp_sent = send_email(title, text)
    ntfy(title, text, priority=5, click=product["url"], tags=["video_game", "rotating_light"],
         email=None if smtp_sent or not email else email)
    send_whatsapp(f"{title}\n{text}")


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
        for product in products:
            results.append((product, fetch_one(page, product)))
            time.sleep(1.5)
        browser.close()
    return results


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
        if "amazon." in page.url and "validatecaptcha" in html.lower():
            btn = page.query_selector("form[action*='validateCaptcha'] button, form[action*='validateCaptcha'] input[type=submit]")
            if btn:
                btn.click()
                page.wait_for_load_state("domcontentloaded", timeout=20000)
                page.wait_for_timeout(2000)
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
            log(f"    -> te duur (max €{product.get('max_price')}), geen melding")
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
