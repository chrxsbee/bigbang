"""Was steht auf api.hifi.lu/authorizationserver/login nach falschem Login?"""
import time
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
    f = p.locator("form[action*='authorizationserver/login']").first
    f.wait_for(state="visible", timeout=20000)
    print("action:", f.get_attribute("action"))
    f.locator("input[type=text], input[type=email]").first.fill("konto1@example.com")
    f.locator("input[name=password]").fill("geheim1")
    f.evaluate("(f, e) => { const u = f.querySelector('input[name=username]'); if (u && !u.value) u.value = e; }", "konto1@example.com")
    t0 = time.time()
    f.evaluate("f => f.requestSubmit ? f.requestSubmit() : f.submit()")
    for i in range(12):
        p.wait_for_timeout(1000)
        try:
            txt = p.evaluate("() => document.body.innerText")
        except Exception as e:  # noqa: BLE001
            txt = f"<{e}>"
        print(f"{time.time() - t0:5.1f}s url={p.url[:60]} :: {' | '.join(txt.split())[:200]}")
    br.close()
