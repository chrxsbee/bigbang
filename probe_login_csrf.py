"""Login-Formular: _csrf-Quelle und Cookies prüfen (Ziel: Login ohne Seitenaufbau per API-POST)."""
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
    f = p.locator("form[action*='authorizationserver/login']").first
    f.wait_for(state="visible", timeout=20000)
    p.wait_for_timeout(2500)
    print("FORM:", f.evaluate("f => f.outerHTML.replace(/\\s+/g, ' ').slice(0, 700)"))
    print("COOKIES:", [(c["name"], c["value"][:24]) for c in ctx.cookies()])
    print("CSRF-FELD:", p.evaluate("() => { const i = document.querySelector(\"form[action*='authorizationserver/login'] input[name=_csrf]\"); return i ? i.value : 'keins'; }"))
    br.close()
