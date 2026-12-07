"""Checkout-Route-Chunks über den Router-Prefetch finden und Actions daraus lesen."""
import re, json
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
SLUG = "B1166895-switch-oled-konsole-weiss"
P = "https://www.hifi.lu/de/p/" + SLUG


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
    p.goto(P, wait_until="commit", timeout=45000)
    p.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    p.request.post(P, data=BODY, timeout=20000, headers={"Next-Action": "40a3679d88cd57a88c6fa0f46b2dde0dbc9cbe9d74",
                                                         "Content-Type": "text/plain;charset=UTF-8",
                                                         "Accept": "text/x-component",
                                                         "Next-Router-State-Tree": __import__("urllib.parse", fromlist=["x"]).quote(PTREE, safe="")})
    p.goto("https://www.hifi.lu/de/einkaufskorb", wait_until="commit", timeout=45000)
    p.wait_for_timeout(6000)
    res = p.evaluate("() => performance.getEntriesByType('resource').map(e => e.name).filter(n => n.includes('/_next/'))")
    print("resources:", len(res))
    for r in res:
        if "bestellen" in r or "checkout" in r:
            print("  ", r)
    found = {}
    for s in res:
        if not s.endswith(".js"):
            continue
        try:
            js = p.evaluate("async (u) => (await fetch(u)).text()", s)
        except Exception:
            continue
        for m in re.finditer(r'createServerReference\)\("([0-9a-f]{20,})"[^)]*?"([A-Za-z]+)"', js):
            found.setdefault(m.group(2), m.group(1))
    print(json.dumps(found, indent=1))
    br.close()
