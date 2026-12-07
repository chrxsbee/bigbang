import json, urllib.parse
from playwright.sync_api import sync_playwright
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
H = "40a3679d88cd57a88c6fa0f46b2dde0dbc9cbe9d74"
SLUG = "B1166895-switch-oled-konsole-weiss"
P = "https://www.hifi.lu/de/p/" + SLUG
C = "https://www.hifi.lu/de/einkaufskorb"


def node(seg, child, n=0):
    return [seg, {"children": child}, None, None, n]


PTREE = json.dumps(["", {"children": [
    ["locale", "de", "d", None],
    node("(site)", node("(product-detail)", node("p", [["id", SLUG, "d", None], node("__PAGE__", {})])))]},
    None, None, 16])
CTREE = json.dumps(["", {"children": [
    ["locale", "de", "d", None],
    node("(site)", node("cart", node("__PAGE__", {}), 4), 8)]}, None, None, 24])
BODY = json.dumps([{"extendedWarranty": False, "selectedServices": [], "pageId": "/p/" + SLUG, "productCode": "B1166895"}])
HDR = {"Content-Type": "text/plain;charset=UTF-8", "Accept": "text/x-component"}


def cart(p):
    p.goto(C, wait_until="commit", timeout=45000)
    p.wait_for_timeout(2500)
    b = p.evaluate("() => document.body.innerText")
    i = b.find("Warenkorb")
    return b[i:i + 160].replace("\n", " | ")


with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    seen = []
    p.on("request", lambda r: seen.append((r.headers.get("next-action"), r.post_data))
         if r.method == "POST" and "next-action" in r.headers else None)
    p.goto(P, wait_until="commit", timeout=45000)
    p.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    p.wait_for_timeout(800)
    p.request.post(P, data=BODY, timeout=20000, headers={**HDR, "Next-Action": H,
                                                         "Next-Router-State-Tree": urllib.parse.quote(PTREE, safe="")})
    print("after add:", cart(p))
    p.evaluate("() => { const o=document.querySelector('#privacy-overlay'); if(o){o.style.display='none';o.style.pointerEvents='none';} }")
    seen.clear()
    p.locator("button[aria-label='Plus']").first.click(timeout=6000)
    p.wait_for_timeout(2500)
    print("PLUS POSTS:", seen)
    print("after plus:", cart(p))
    # remove via action
    r = p.request.post(C, data=json.dumps([{"productCode": "B1166895"}]), timeout=15000,
                       headers={**HDR, "Next-Action": "40cbade8d4c20cc0cc0eca9ba843c1932d46f76bbc",
                                "Next-Router-State-Tree": urllib.parse.quote(CTREE, safe="")})
    print("remove POST", r.status, len(r.text()))
    print("after remove:", cart(p))
    br.close()
