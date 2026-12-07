import json, urllib.parse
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
    node("(site)", node("(product-detail)", node("p", [["id", SLUG, "d", None], node("__PAGE__", {})])))]},
    None, None, 16])
BODY = json.dumps([{"extendedWarranty": False, "selectedServices": [], "pageId": "/p/" + SLUG, "productCode": "B1166895"}])

with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    seen = []
    p.on("request", lambda r: seen.append((r.url, dict(r.headers), r.post_data)) if r.method == "POST" and "next-action" in r.headers else None)
    p.goto(P, wait_until="commit", timeout=45000)
    p.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    p.wait_for_timeout(1200)
    p.request.post(P, data=BODY, timeout=20000, headers={"Next-Action": H, "Content-Type": "text/plain;charset=UTF-8",
                                                         "Accept": "text/x-component", "Next-Router-State-Tree": urllib.parse.quote(TREE, safe="")})
    p.goto(C, wait_until="commit", timeout=45000)
    p.wait_for_timeout(3000)
    p.evaluate("() => { const o=document.querySelector('#privacy-overlay'); if(o){o.style.display='none';o.style.pointerEvents='none';} }")
    # Menge +1 falls vorhanden
    for sel in ("button[aria-label*='us']", "button:has-text('+')"):
        try:
            b = p.locator(sel).first
            if b.is_visible(timeout=800):
                b.click(timeout=3000)
                p.wait_for_timeout(2500)
                print("clicked qty via", sel)
                break
        except Exception:
            continue
    try:
        p.locator("button:has-text('Entfernen')").first.click(timeout=5000)
        p.wait_for_timeout(2500)
        print("clicked remove")
    except Exception as e:
        print("remove fail", str(e).splitlines()[0][:60])
    for u, h, b in seen:
        print("URL", u)
        print("ACTION", h.get("next-action"))
        print("BODY", (b or "")[:300])
    br.close()
