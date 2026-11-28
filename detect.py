"""
Pure HTML analysis: given a fetched product page, decide whether the PS5 on
it can be bought right now. Kept free of Playwright/network code so it can
be unit-tested against saved HTML.

Statuses:
  IN_STOCK      orderable (in stock, pre-order or back-order)
  MAYBE         page looks orderable but there's no structured data to confirm it
  QUEUE         a Queue-it waiting room is active (PlayStation Direct drop!)
  OUT_OF_STOCK  explicitly not orderable
  BLOCKED       bot protection / captcha page instead of the product page
  UNKNOWN       couldn't tell
"""
import json
import re

from bs4 import BeautifulSoup

IN_STOCK = "IN_STOCK"
MAYBE = "MAYBE"
QUEUE = "QUEUE"
OUT_OF_STOCK = "OUT_OF_STOCK"
BLOCKED = "BLOCKED"
UNKNOWN = "UNKNOWN"
ERROR = "ERROR"

ORDERABLE = {IN_STOCK, MAYBE, QUEUE}

OUT_PHRASES = [
    "tijdelijk uitverkocht", "uitverkocht", "niet leverbaar", "niet op voorraad",
    "momenteel niet verkrijgbaar", "niet beschikbaar", "binnenkort beschikbaar",
    "currently unavailable", "out of stock", "sold out",
    "derzeit nicht verfügbar", "ausverkauft", "nicht verfügbar",
    "actuellement indisponible", "rupture de stock", "indisponible",
    "no disponible", "sin stock", "agotado",
]
CART_PHRASES = [
    "in winkelwagen", "in mijn winkelwagen", "in winkelmandje", "toevoegen aan winkelwagen",
    "add to cart", "add to basket", "in den einkaufswagen", "in den warenkorb",
    "ajouter au panier", "añadir a la cesta",
]
SHIP_PHRASES = [
    "niet worden verstuurd naar", "bezorglocatie", "cannot be shipped to", "can't be shipped",
    "lieferort", "ne peut pas être expédié", "no se puede enviar",
]
BLOCK_TITLES = [
    "access denied", "robot check", "just a moment", "attention required",
    "pardon our interruption", "captcha", "toegang geweigerd", "are you a robot",
]


def parse_eur(text):
    """'€ 1.599,00' / '599,99' / '599.99' / '649,-' / 'EUR 649' -> float or None."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).replace("\xa0", " ").replace(" ", " ")
    m = re.search(r"(\d{1,3}(?:[.\s]\d{3})+|\d+)(?:([.,])(\d{1,2}|-{1,2}))?", s)
    if not m:
        return None
    whole = re.sub(r"[.\s]", "", m.group(1))
    frac = m.group(3)
    if frac and frac.isdigit():
        # "599.99" (dot decimal) vs "1.599" (dot thousands): group(1) already
        # swallowed dot-thousands groups of exactly 3 digits, so a remaining
        # 1-2 digit fraction is a real decimal part.
        return float(f"{whole}.{frac}")
    return float(whole)


def _iter_jsonld(soup):
    for tag in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        raw = tag.string or tag.get_text() or ""
        try:
            data = json.loads(raw.strip())
        except Exception:
            continue
        stack = [data]
        while stack:
            node = stack.pop(0)
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                yield node
                if "@graph" in node:
                    stack.append(node["@graph"])


def _is_product(node):
    t = node.get("@type")
    types = t if isinstance(t, list) else [t]
    return any(isinstance(x, str) and x.lower() in ("product", "productgroup", "individualproduct") for x in types)


def jsonld_offer(soup):
    """First Product's offer -> (availability_str or None, price or None)."""
    for node in _iter_jsonld(soup):
        if not _is_product(node) or "offers" not in node:
            continue
        offers = node["offers"]
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        if not isinstance(offers, dict):
            continue
        inner = offers.get("offers")
        if isinstance(inner, list) and inner and isinstance(inner[0], dict) and not offers.get("availability"):
            offers = inner[0]
        avail = offers.get("availability")
        price = parse_eur(offers.get("price", offers.get("lowPrice")))
        if avail or price is not None:
            return (str(avail) if avail else None), price
    return None, None


def _availability_status(avail):
    a = avail.rsplit("/", 1)[-1].lower()
    if a in ("instock", "preorder", "presale", "backorder", "limitedavailability", "onlineonly", "instoreonly"):
        return IN_STOCK
    if a in ("outofstock", "soldout", "discontinued", "instoreonlyunavailable"):
        return OUT_OF_STOCK
    return None


def _page_text(soup):
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).lower()


def _blocked(soup, html, http_status):
    title = (soup.title.get_text() if soup.title else "").strip().lower()
    if any(b in title for b in BLOCK_TITLES):
        return True
    low = html.lower()
    if "validatecaptcha" in low or "/errors/validatecaptcha" in low:
        return True
    if http_status in (403, 429, 503) and len(html) < 20000:
        return True
    return False


def is_queue(final_url, html):
    u = (final_url or "").lower()
    if "queue-it.net" in u or "queue.playstation" in u:
        return True
    low = html.lower()
    return "queue-it" in low and any(
        p in low for p in ("you are now in line", "je staat nu in de rij", "wachtrij", "waiting room", "queueit_")
    )


def analyze_amazon(soup, html):
    def text_of(sel):
        el = soup.select_one(sel)
        return re.sub(r"\s+", " ", el.get_text(" ")).strip() if el else ""

    price = None
    for sel in (
        "#corePrice_feature_div .a-offscreen",
        "#corePriceDisplay_desktop_feature_div .a-offscreen",
        "#apex_desktop .a-price .a-offscreen",
        "#centerCol .a-price .a-offscreen",
        "#price_inside_buybox",
    ):
        price = parse_eur(text_of(sel))
        if price:
            break

    seller = ""
    for sel in ("#merchantInfoFeature_feature_div .offer-display-feature-text",
                "#sellerProfileTriggerId", "#merchant-info", "#tabular-buybox"):
        seller = text_of(sel)
        if seller:
            break
    by_amazon = sold_by_amazon(soup, text_of)

    availability = text_of("#availability").lower()
    has_cart = soup.select_one("#add-to-cart-button, #buy-now-button") is not None

    def out(status, note, p=price):
        return {"status": status, "price": p, "seller": seller[:80], "sold_by_amazon": by_amazon, "note": note}

    if not soup.select_one("#productTitle") and not availability:
        return out(UNKNOWN, "geen productpagina (listing bestaat niet meer?)", None)
    if any(p in availability for p in SHIP_PHRASES):
        # Buy box hidden because of the delivery address, not because it's sold out.
        return out(UNKNOWN, "bezorglocatie: " + availability[:60])
    if has_cart and not any(p in availability for p in OUT_PHRASES):
        return out(IN_STOCK, availability[:80])
    return out(OUT_OF_STOCK, availability[:80])


# "Sold by Amazon" in each store's language (old single-line buy box layout).
_SOLD_BY_AMAZON = re.compile(
    r"(verkocht door|sold by|verkauf(t)? (von|durch)|vendu par|vendido por)\s+amazon", re.I)
_NOT_NEW_AMAZON = ("warehouse", "resale", "renewed", "second chance")  # Amazon's used/refurbished arms


def sold_by_amazon(soup, text_of):
    """True only when Amazon itself is the seller of the buy-box offer.
    Third-party sellers (even when Amazon ships for them) and Amazon's
    used-goods arms don't count. None = couldn't tell (treated as 'no')."""
    if soup.select_one("#sellerProfileTriggerId"):
        return False  # link to a third-party seller's profile
    merchant = text_of("#merchantInfoFeature_feature_div .offer-display-feature-text").lower()
    if merchant:
        return merchant.startswith("amazon") and not any(w in merchant for w in _NOT_NEW_AMAZON)
    legacy = text_of("#merchant-info").lower()
    if legacy:
        return bool(_SOLD_BY_AMAZON.search(legacy)) and not any(w in legacy for w in _NOT_NEW_AMAZON)
    return None


def analyze(html, final_url="", http_status=200, product=None):
    product = product or {}
    soup = BeautifulSoup(html or "", "html.parser")

    if is_queue(final_url, html or ""):
        return {"status": QUEUE, "price": None, "seller": "", "note": "wachtrij actief"}
    if _blocked(soup, html or "", http_status):
        return {"status": BLOCKED, "price": None, "seller": "", "note": f"bot-blokkade (HTTP {http_status})"}
    if product.get("queue_only"):
        return {"status": UNKNOWN, "price": None, "seller": "", "note": "geen wachtrij"}

    host = (final_url or product.get("url", "")).lower()
    if "amazon." in host:
        return analyze_amazon(soup, html)

    avail, price = jsonld_offer(soup)
    if avail:
        status = _availability_status(avail)
        if status:
            return {"status": status, "price": price, "seller": "", "note": avail.rsplit("/", 1)[-1]}

    text = _page_text(soup)
    if any(p in text for p in OUT_PHRASES):
        return {"status": OUT_OF_STOCK, "price": price, "seller": "", "note": "tekst: uitverkocht"}
    if any(p in text for p in CART_PHRASES):
        return {"status": MAYBE, "price": price, "seller": "", "note": "bestelknop gevonden, geen bevestiging"}
    return {"status": UNKNOWN, "price": price, "seller": "", "note": "niets herkend"}
