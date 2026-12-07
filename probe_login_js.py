"""Prüft die Login-Erkennungs-JS im Browser (Erfolg/Ablehnung)."""
import time
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
JS = """() => {
    const u = location.href;
    if (u.includes('www.hifi.lu') && !u.includes('/anmeldung')) return 'ok';
    const f = document.querySelector("form[action*='authorizationserver/login']");
    const t = f && f.parentElement ? f.parentElement.innerText : '';
    if (/falsch|ungültig|incorrect|invalide|nicht korrekt|bad credentials/i.test(t)) return 'err';
    return false;
}"""
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    p = br.new_context(locale="de-LU", user_agent=UA).new_page()
    p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
    f = p.locator("form[action*='authorizationserver/login']").first
    f.wait_for(state="visible", timeout=20000)
    f.locator("input[type=text], input[type=email]").first.fill("konto1@example.com")
    f.locator("input[name=password]").fill("geheim1")
    f.evaluate("(f, e) => { const u = f.querySelector('input[name=username]'); if (u && !u.value) u.value = e; }", "konto1@example.com")
    f.evaluate("f => f.requestSubmit ? f.requestSubmit() : f.submit()")
    t0 = time.time()
    for _ in range(12):
        p.wait_for_timeout(1000)
        print(round(time.time() - t0, 1), "->", p.evaluate(JS))
    br.close()
