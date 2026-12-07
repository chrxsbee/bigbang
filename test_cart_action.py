"""Live-Test des Server-Action-Warenkorbs (add / qty / remove) ohne Klick-Kette."""
import time
from playwright.sync_api import sync_playwright
import shopcheckout as sc

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
SITE = {"name": "Test Switch OLED", "code": "B1166895", "qty": 2,
        "url": "https://www.hifi.lu/de/p/B1166895-switch-oled-konsole-weiss"}

with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    page = ctx.new_page()
    ck = sc.HifiCheckout(lambda: ctx, lambda m: print(m), lambda *a, **k: None)
    t0 = time.time()
    page.goto(SITE["url"], wait_until="commit", timeout=45000)
    page.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    print("add:", ck.add_to_cart(page, SITE, t0), round(time.time() - t0, 2), "s")
    ok, info, removed, total = ck.prepare_cart(page, SITE, t0)
    print("prepare:", ok, info, "removed:", [r["code"] for r in removed], round(time.time() - t0, 2), "s")
    print("rows:", page.evaluate(sc.JS_CART)["rows"])
    print("remove:", ck.remove(page, SITE["code"]), round(time.time() - t0, 2), "s")
    print("rows danach:", page.evaluate(sc.JS_CART)["rows"])
    br.close()
