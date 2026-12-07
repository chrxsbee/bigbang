"""Checkout-Server-Actions mitschneiden (Adresse / Versandart / Zahlung)."""
import json, urllib.parse
from playwright.sync_api import sync_playwright
import shopcheckout as sc

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
SLUG = "B1166895-switch-oled-konsole-weiss"
P = "https://www.hifi.lu/de/p/" + SLUG
PROF = {"vorname": "Max", "nachname": "Muster", "strasse": "Rue de la Gare 1", "plz": "L-1611",
        "ort": "Luxemburg", "land": "LU", "telefon": "+352621123456", "email": "max@example.com"}


def node(seg, child, n=0):
    return [seg, {"children": child}, None, None, n]


PTREE = json.dumps(["", {"children": [
    ["locale", "de", "d", None],
    node("(site)", node("(product-detail)", node("p", [["id", SLUG, "d", None], node("__PAGE__", {})])))]},
    None, None, 16])
BODY = json.dumps([{"extendedWarranty": False, "selectedServices": [], "pageId": "/p/" + SLUG, "productCode": "B1166895"}])

with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    seen = []
    p.on("request", lambda r: seen.append((r.url, r.headers.get("next-action"), r.post_data))
         if r.method == "POST" and "next-action" in r.headers else None)
    p.goto(P, wait_until="commit", timeout=45000)
    p.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    p.request.post(P, data=BODY, timeout=20000, headers={"Next-Action": "40a3679d88cd57a88c6fa0f46b2dde0dbc9cbe9d74",
                                                         "Content-Type": "text/plain;charset=UTF-8",
                                                         "Accept": "text/x-component",
                                                         "Next-Router-State-Tree": urllib.parse.quote(PTREE, safe="")})
    p.goto("https://www.hifi.lu/de/bestellen/lieferadresse", wait_until="commit", timeout=45000)
    p.wait_for_timeout(4000)
    print("URL:", p.url)
    print("FIELDS:", p.evaluate("() => [...document.querySelectorAll('main [name]')].map(e => e.name).slice(0, 25)"))
    p.evaluate("() => { const o=document.querySelector('#privacy-overlay'); if(o){o.style.display='none';o.style.pointerEvents='none';} }")
    vals = {"firstName": PROF["vorname"], "lastName": PROF["nachname"], "deliveryStreet": PROF["strasse"],
            "deliveryStreetNumber": "1", "deliveryFormattedLocation": "L-1611 Luxemburg",
            "phone": PROF["telefon"], "email": PROF["email"]}
    print("filled:", p.evaluate(sc.JS_FILL_ADDRESS, [vals, "LU"]))
    p.wait_for_timeout(1200)
    seen.clear()
    try:
        p.locator("main button:has-text('Weiter')").first.click(timeout=6000)
        p.wait_for_timeout(4000)
    except Exception as e:
        print("weiter fail", str(e).splitlines()[0][:70])
    print("URL2:", p.url)
    for u, a, b in seen:
        print("POST", u, "ACTION", a, "BODY", (b or "")[:400])
    br.close()
