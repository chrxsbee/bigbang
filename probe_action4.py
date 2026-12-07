import json, time, urllib.parse
from playwright.sync_api import sync_playwright
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
H = "40a3679d88cd57a88c6fa0f46b2dde0dbc9cbe9d74"
SLUG = "B1166895-switch-oled-konsole-weiss"
P = "https://www.hifi.lu/de/p/" + SLUG
C = "https://www.hifi.lu/de/einkaufskorb"
def node(seg, child):
    return [seg, {"children": child}, None, None, 0]


TREE = json.dumps(["", {"children": [
    ["locale", "de", "d", None],
    node("(site)", node("(product-detail)", node("p", [
        ["id", SLUG, "d", None],
        node("__PAGE__", {})]))) ]}, None, None, 16])
BODY = json.dumps([{"extendedWarranty": False, "selectedServices": [], "pageId": "/p/" + SLUG, "productCode": "B1166895"}])


def cart(p):
    p.goto(C, wait_until="commit", timeout=45000)
    p.wait_for_timeout(2500)
    b = p.evaluate("() => document.body.innerText")
    return ("B1166895" in b, "Entfernen" in b)


with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto(P, wait_until="commit", timeout=45000)
    p.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    p.wait_for_timeout(1500)
    for label, hdrs in (("ohne tree", {"Next-Action": H, "Content-Type": "text/plain;charset=UTF-8", "Accept": "text/x-component"}),
                        ("mit tree", {"Next-Action": H, "Content-Type": "text/plain;charset=UTF-8", "Accept": "text/x-component",
                                      "Next-Router-State-Tree": urllib.parse.quote(TREE, safe="")})):
        t = time.time()
        r = p.request.post(P, data=BODY, timeout=20000, headers=hdrs)
        txt = r.text()
        print(label, "->", r.status, round(time.time() - t, 2), "len", len(txt), "| err:", "errors" in txt[:400])
        print("   cart:", cart(p))
        if cart(p)[0]:
            break
    br.close()
