"""Login-Klick: Feldwert + Fehlertext prüfen (warum sofort 'err'?)."""
import time
from playwright.sync_api import sync_playwright
import shopcheckout as sc

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    ck = sc.HifiCheckout(lambda: ctx, lambda m: print(m), lambda *a, **k: None)
    p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
    f = p.locator("form[action*='authorizationserver/login']").first
    f.wait_for(state="visible", timeout=20000)
    ck._consent(p)
    vis = f.locator("input[type=text], input[type=email]").first
    vis.fill("konto1@example.com")
    f.locator("input[name=password]").fill("geheim1")
    print("wert email:", vis.input_value(), "| pw:", f.locator("input[name=password]").input_value())
    t0 = time.time()
    f.locator("button[type=submit]").first.click(timeout=5000)
    for _ in range(10):
        p.wait_for_timeout(700)
        err = p.evaluate("""() => { const f = document.querySelector("form[action*='authorizationserver/login']");
            const b = f && f.parentElement; const e = b && b.querySelector('[class*=text-error]');
            return e ? e.innerText.trim() : ''; }""")
        print(round(time.time() - t0, 1), "url:", p.url[:60], "| err:", err)
    br.close()
