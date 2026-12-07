"""addMultipleProductsToCart: Body-Form ermitteln (Menge in einem POST statt N POSTs)."""
import json, urllib.parse
from playwright.sync_api import sync_playwright
import shopcheckout as sc

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
SLUG = "B1166895-switch-oled-konsole-weiss"
CODE = "B1166895"
P = "https://www.hifi.lu/de/p/" + SLUG


def node(seg, child, n=0):
    return [seg, {"children": child}, None, None, n]


PTREE = json.dumps(["", {"children": [
    ["locale", "de", "d", None],
    node("(site)", node("(product-detail)", node("p", [["id", SLUG, "d", None], node("__PAGE__", {})])))]},
    None, None, 16])

SHAPES = [
    [{"pageId": "/p/" + SLUG, "productCode": CODE, "quantity": 3}],
    [{"products": [{"productCode": CODE, "quantity": 3}], "pageId": "/p/" + SLUG}],
    [{"productCode": CODE, "quantity": 3, "pageId": "/p/" + SLUG, "extendedWarranty": False, "selectedServices": []}],
    [{"items": [{"productCode": CODE, "quantity": 3}], "pageId": "/p/" + SLUG}],
]

with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto(P, wait_until="commit", timeout=45000)
    p.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    h = p.evaluate(sc.JS_SCAN_ACTIONS) if hasattr(sc, "JS_SCAN_ACTIONS") else None
    # Hash direkt aus den Bundles
    import re
    srcs = re.findall(r'src="(/_next/static/[^"]+\.js)"', p.content())
    h = None
    for s in srcs:
        js = p.evaluate("async (u) => (await fetch(u)).text()", s)
        m = re.search(r'createServerReference\)\("([0-9a-f]{20,})"[^)]*?"addMultipleProductsToCart"', js)
        if m:
            h = m.group(1)
            break
    print("hash:", h)
    for i, body in enumerate(SHAPES):
        r = p.request.post(P, data=json.dumps(body), timeout=15000, headers={
            "Next-Action": h, "Content-Type": "text/plain;charset=UTF-8",
            "Accept": "text/x-component", "Next-Router-State-Tree": urllib.parse.quote(PTREE, safe="")})
        txt = r.text()
        print(i, r.status, "errors" in txt[:600], txt[:160].replace("\n", " "))
        p.goto("https://www.hifi.lu/de/einkaufskorb", wait_until="commit", timeout=45000)
        p.wait_for_timeout(2500)
        print("   Korb:", p.evaluate(sc.JS_CART))
        p.goto(P, wait_until="commit", timeout=45000)
        p.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    br.close()
