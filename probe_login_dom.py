"""DOM der Login-Box vor/nach dem Submit vergleichen – welches Element trägt die Fehlermeldung?"""
import time
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
DUMP = """() => {
    const f = document.querySelector("form[action*='authorizationserver/login']");
    if (!f) return 'KEIN FORMULAR';
    const box = f.parentElement;
    return [...box.querySelectorAll('*')].filter(e => !e.children.length && (e.innerText || '').trim())
        .map(e => e.tagName + '[' + (e.className || '') + '] :: ' + e.innerText.trim().slice(0, 80)).join('\\n');
}"""
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    p = br.new_context(locale="de-LU", user_agent=UA).new_page()
    p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
    f = p.locator("form[action*='authorizationserver/login']").first
    f.wait_for(state="visible", timeout=20000)
    print("--- VORHER ---")
    print(p.evaluate(DUMP))
    f.locator("input[type=text], input[type=email]").first.fill("konto1@example.com")
    f.locator("input[name=password]").fill("geheim1")
    f.evaluate("(f, e) => { const u = f.querySelector('input[name=username]'); if (u && !u.value) u.value = e; }", "konto1@example.com")
    f.evaluate("f => f.requestSubmit ? f.requestSubmit() : f.submit()")
    p.wait_for_timeout(9000)
    print("--- NACHHER ---")
    print(p.evaluate(DUMP))
    br.close()
