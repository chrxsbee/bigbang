"""Login-Ablehnung: welcher Text steht nach dem Submit auf der Seite?"""
import time
from playwright.sync_api import sync_playwright
import shopcheckout as sc

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
    f = p.locator("form[action*='authorizationserver/login']").first
    f.wait_for(state="visible", timeout=20000)
    f.locator("input[type=text], input[type=email]").first.fill("konto1@example.com")
    f.locator("input[name=password]").fill("geheim1")
    f.evaluate("(f, e) => { const u = f.querySelector('input[name=username]'); if (u && !u.value) u.value = e; }", "konto1@example.com")
    t0 = time.time()
    f.locator("button[type=submit]").first.click(timeout=5000)
    for i in range(14):
        p.wait_for_timeout(1000)
        try:
            txt = p.evaluate("() => document.body.innerText")
        except Exception as e:  # noqa: BLE001
            txt = f"<{e}>"
        print(f"{time.time() - t0:5.1f}s url={p.url[:70]} len={len(txt)} :: {' | '.join(txt.split())[:220]}")
        if i > 3 and "anmeldung" not in p.url:
            break
    br.close()
