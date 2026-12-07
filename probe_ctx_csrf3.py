"""Repro 3: Formularinhalt nach Produktseite."""
import time
import backend

pool = backend.Pool(workers=1, headless=True, log=lambda m: None)
pool.start()
time.sleep(0.5)
w = pool.workers[0]
w._key = ("cart-profile-konto1", "")
ctx = w.get_ctx()
p = ctx.pages[0] if ctx.pages else ctx.new_page()
p.goto("https://www.hifi.lu/de/p/B1166895-switch-oled-konsole-weiss", wait_until="commit", timeout=45000)
p.wait_for_timeout(1500)
p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
p.wait_for_timeout(4000)
print("FORMS:", p.evaluate("() => [...document.querySelectorAll('form')].map(f => (f.getAttribute('action') || '-') + ' | inputs=' + f.querySelectorAll('input').length)"))
print("HTML:", p.evaluate("() => { const f = document.querySelector(\"form[action*='authorizationserver/login']\"); return f ? f.outerHTML.replace(/\\s+/g, ' ').slice(0, 260) : 'KEIN FORM'; }"))
print("cookies:", [c["name"] for c in ctx.cookies()][:14])
pool.stop()
