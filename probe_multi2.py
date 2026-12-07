"""addMultipleProductsToCart: zweite Runde – Item-Form + Warenkorb-Tree."""
import json, urllib.parse, re
from playwright.sync_api import sync_playwright
import shopcheckout as sc

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
SLUG = "B1166895-switch-oled-konsole-weiss"
CODE = "B1166895"
P = "https://www.hifi.lu/de/p/" + SLUG
CART = "https://www.hifi.lu/de/einkaufskorb"


def node(seg, child, n=0):
    return [seg, {"children": child}, None, None, n]


CTREE = urllib.parse.quote(json.dumps(["", {"children": [
    ["locale", "de", "d", None], node("(site)", node("cart", node("__PAGE__", {}), 4), 8)]}, None, None, 24]), safe="")

SHAPES = [
    [{"productCode": CODE, "quantity": 3}],
    [{"code": CODE, "qty": 3}],
    [{"productCode": CODE, "quantity": 3, "pageId": "/einkaufskorb"}],
    [{"productCode": CODE, "amount": 3, "pageId": "/einkaufskorb"}],
]

with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto(CART, wait_until="commit", timeout=45000)
    p.wait_for_timeout(2500)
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
        r = p.request.post(CART, data=json.dumps(body), timeout=15000, headers={
            "Next-Action": h, "Content-Type": "text/plain;charset=UTF-8",
            "Accept": "text/x-component", "Next-Router-State-Tree": CTREE})
        txt = r.text()
        print(i, r.status, "ERR" if "errors" in txt[:600] else "ok", txt[:120].replace("\n", " "))
        p.goto(CART, wait_until="commit", timeout=45000)
        p.wait_for_timeout(2500)
        print("   Korb:", p.evaluate(sc.JS_CART))
    br.close()
