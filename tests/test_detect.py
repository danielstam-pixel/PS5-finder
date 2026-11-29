import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import detect  # noqa: E402
import watcher  # noqa: E402


def ld(avail, price="599.99", typ="Product"):
    data = {"@context": "https://schema.org", "@type": typ, "name": "PS5",
            "offers": {"@type": "Offer", "price": price, "availability": f"https://schema.org/{avail}"}}
    return f'<html><head><title>PS5</title><script type="application/ld+json">{json.dumps(data)}</script></head><body>x</body></html>'


def test_parse_eur():
    assert detect.parse_eur("€ 1.599,00") == 1599.0
    assert detect.parse_eur("599,99") == 599.99
    assert detect.parse_eur("599.99") == 599.99
    assert detect.parse_eur("649,-") == 649.0
    assert detect.parse_eur("1.599") == 1599.0
    assert detect.parse_eur("1\xa0084,99\xa0€") == 1084.99
    assert detect.parse_eur("") is None


def test_jsonld_in_and_out():
    r = detect.analyze(ld("InStock"), "https://www.coolblue.nl/product/1")
    assert r["status"] == detect.IN_STOCK and r["price"] == 599.99
    assert detect.analyze(ld("OutOfStock"), "https://www.mediamarkt.nl/x")["status"] == detect.OUT_OF_STOCK
    assert detect.analyze(ld("PreOrder"), "https://www.bol.com/x")["status"] == detect.IN_STOCK


def test_jsonld_graph_and_offer_list():
    data = {"@graph": [{"@type": "BreadcrumbList"},
                       {"@type": "Product", "offers": [{"price": 899.99, "availability": "OutOfStock"}]}]}
    html = f'<script type="application/ld+json">{json.dumps(data)}</script>'
    r = detect.analyze(html, "https://direct.playstation.com/nl-nl/x")
    assert r["status"] == detect.OUT_OF_STOCK and r["price"] == 899.99


def test_text_fallback_out_beats_cart_buttons():
    html = "<html><body><h1>PS5</h1><p>Tijdelijk uitverkocht</p><button>In winkelwagen</button></body></html>"
    assert detect.analyze(html, "https://www.coolblue.nl/x")["status"] == detect.OUT_OF_STOCK


def test_text_fallback_maybe():
    html = "<html><body><h1>PS5</h1><button>In winkelwagen</button></body></html>"
    assert detect.analyze(html, "https://www.coolblue.nl/x")["status"] == detect.MAYBE


def test_blocked_and_queue():
    assert detect.analyze("<title>Access Denied</title>", "https://www.bol.com/x", 403)["status"] == detect.BLOCKED
    assert detect.analyze("<html></html>", "https://playstation.queue-it.net/?c=sony")["status"] == detect.QUEUE
    queue_only = {"queue_only": True}
    assert detect.analyze(ld("InStock"), "https://direct.playstation.com/nl-nl/hardware/ps5", 200, queue_only)["status"] == detect.UNKNOWN


AMAZON_IN = """<html><head><title>Amazon.nl: PS5</title></head><body>
<span id="productTitle">PlayStation 5</span>
<div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">599,99&nbsp;€</span></span></div>
<div id="availability"><span>Op voorraad</span></div>
<div id="merchantInfoFeature_feature_div"><span class="offer-display-feature-text">Amazon</span></div>
<input id="add-to-cart-button" type="submit"></body></html>"""

AMAZON_OUT = """<html><head><title>Amazon.nl: PS5</title></head><body>
<span id="productTitle">PlayStation 5</span>
<div id="availability"><span>Momenteel niet verkrijgbaar.</span></div></body></html>"""

AMAZON_CAPTCHA = """<html><head><title>Amazon.nl</title></head><body>
<form action="/errors/validateCaptcha"><button>Doorgaan met winkelen</button></form></body></html>"""


def test_amazon():
    r = detect.analyze(AMAZON_IN, "https://www.amazon.nl/dp/X")
    assert r["status"] == detect.IN_STOCK and r["price"] == 599.99 and r["seller"] == "Amazon"
    assert detect.analyze(AMAZON_OUT, "https://www.amazon.nl/dp/X")["status"] == detect.OUT_OF_STOCK
    assert detect.analyze(AMAZON_CAPTCHA, "https://www.amazon.nl/dp/X")["status"] == detect.BLOCKED


def test_decide_alerts_once_and_respects_max_price():
    p = {"id": "a", "max_price": 650}
    ok = {"status": detect.IN_STOCK, "price": 599.99}
    entry, ev = watcher.decide(p, ok, None)
    assert ev == ["stock"]
    _, ev = watcher.decide(p, ok, entry)
    assert ev == []  # no repeat while still in stock
    _, ev = watcher.decide(p, {"status": detect.IN_STOCK, "price": 1599.0}, None)
    assert ev == []  # scalper price


def test_only_stock_alerts_never_status_messages():
    p = {"id": "a", "max_price": 650}
    prev = None
    for status in (detect.BLOCKED, detect.UNKNOWN, detect.ERROR) * 20:
        prev, ev = watcher.decide(p, {"status": status, "price": None}, prev)
        assert ev == []


def test_unreadable_page_does_not_cause_duplicate_alert():
    p = {"id": "a", "max_price": 650}
    ok = {"status": detect.IN_STOCK, "price": 599.99}
    prev, ev = watcher.decide(p, ok, None)
    assert ev == ["stock"]
    prev, ev = watcher.decide(p, {"status": detect.UNKNOWN, "price": None}, prev)
    assert ev == []
    prev, ev = watcher.decide(p, ok, prev)
    assert ev == []  # still the same availability, no second alert
    prev, ev = watcher.decide(p, {"status": detect.OUT_OF_STOCK, "price": 599.99}, prev)
    prev, ev = watcher.decide(p, ok, prev)
    assert ev == ["stock"]  # genuinely back in stock -> alert again

def test_amazon_fr_es_out_of_stock():
    for txt, host in (("Actuellement indisponible.", "amazon.fr"), ("Temporalmente sin stock.", "amazon.es"),
                      ("No disponible.", "amazon.es")):
        html = (f'<html><body><span id="productTitle">PS5</span><div id="availability">{txt}</div>'
                f'<input id="add-to-cart-button"></body></html>')
        assert detect.analyze(html, f"https://www.{host}/dp/X")["status"] == detect.OUT_OF_STOCK, txt


def test_amazon_es_in_stock():
    html = ('<html><body><span id="productTitle">PS5</span><div id="availability">En stock</div>'
            '<div id="corePrice_feature_div"><span class="a-offscreen">549,99 €</span></div>'
            '<input id="add-to-cart-button"></body></html>')
    r = detect.analyze(html, "https://www.amazon.es/dp/X")
    assert r["status"] == detect.IN_STOCK and r["price"] == 549.99


def test_amazon_shipping_location_is_not_out_of_stock():
    html = ('<html><body><span id="productTitle">PS5</span><div id="availability">'
            'Dit item kan niet worden verstuurd naar de door jou geselecteerde bezorglocatie.</div></body></html>')
    assert detect.analyze(html, "https://www.amazon.de/dp/X")["status"] == detect.UNKNOWN


def test_amazon_redirect_to_homepage_is_unknown():
    html = "<html><head><title>Amazon.nl: Groot aanbod</title></head><body>homepage</body></html>"
    assert detect.analyze(html, "https://www.amazon.nl/")["status"] == detect.UNKNOWN


def amazon_page(merchant_html):
    return ('<html><body><span id="productTitle">PS5</span><div id="availability">Op voorraad</div>'
            '<div id="corePrice_feature_div"><span class="a-offscreen">599,99 €</span></div>'
            f'{merchant_html}<input id="add-to-cart-button"></body></html>')


def test_amazon_seller_rules():
    p = {"id": "a", "max_price": 650, "url": "https://www.amazon.nl/dp/X"}
    cases = {
        '<div id="merchantInfoFeature_feature_div"><span class="offer-display-feature-text">Amazon</span></div>': True,
        '<div id="merchantInfoFeature_feature_div"><span class="offer-display-feature-text">Amazon EU S.à r.l.</span></div>': True,
        '<div id="merchantInfoFeature_feature_div"><span class="offer-display-feature-text">Amazon Warehouse</span></div>': False,
        '<div id="merchantInfoFeature_feature_div"><span class="offer-display-feature-text">GameDealz</span></div>': False,
        '<a id="sellerProfileTriggerId">GameDealz</a>': False,
        '<div id="merchant-info">Verzonden en verkocht door Amazon.</div>': True,
        '<div id="merchant-info">Vendu par ConsoleShop et expédié par Amazon.</div>': False,
        '': False,  # seller unknown -> no alert
    }
    for merchant, want in cases.items():
        r = detect.analyze(amazon_page(merchant), "https://www.amazon.nl/dp/X")
        assert r["status"] == detect.IN_STOCK, merchant
        assert watcher.is_alertable(p, r) is want, merchant


def test_seller_rule_only_for_amazon():
    p = {"id": "c", "max_price": 650, "url": "https://www.coolblue.nl/product/1"}
    assert watcher.is_alertable(p, {"status": detect.IN_STOCK, "price": 599.0})


def test_location_applied_detects_silent_us_fallback():
    assert watcher.location_applied("10115 Berlin‌", "10115")
    assert watcher.location_applied("Madrid 28001‌", "28001")
    assert watcher.location_applied("1012 Amsterdam", "1012 AB")
    assert not watcher.location_applied("Verenigde Staten", "10115")
    assert not watcher.location_applied("Estados Unidos", "28001")
    assert not watcher.location_applied("Actualizar ubicación", "28001")
    assert not watcher.location_applied("", "75001")
