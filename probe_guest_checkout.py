"""Probe: echte _fill_address auf der Gast-Adressseite – Zustand dumpen."""
import time
import backend
import shopcheckout as sc

pool = backend.Pool(workers=1, headless=True, log=print)
pool.start()
time.sleep(0.5)
w = pool.workers[0]
w._key = ("cart-profile-guest9", "")
ctx = w.get_ctx()
p = ctx.pages[0] if ctx.pages else ctx.new_page()
p.goto("https://www.hifi.lu/de/p/B1166895-switch-oled-konsole-weiss", wait_until="commit", timeout=45000)
p.wait_for_timeout(1200)
p.locator("main button:has-text('Jetzt kaufen')").first.click(timeout=8000)
p.wait_for_timeout(2000)
p.goto("https://www.hifi.lu/de/bestellen/lieferadresse", wait_until="commit", timeout=45000)
for _ in range(100):
    if "anmeld" in p.url:
        break
    p.wait_for_timeout(100)
p.wait_for_timeout(1200)
p.locator("main button:has-text('als Gast')").first.click(timeout=8000)
p.wait_for_selector("[name=guestEmail]", state="visible", timeout=8000)
p.fill("[name=guestEmail]", "gast@example.com")
p.locator("main button:has-text('Weiter')").first.click(timeout=6000)
print("Gast ok, URL:", p.url)
p.wait_for_selector("[name=firstName]", state="attached", timeout=12000)
p.wait_for_timeout(1000)
print("select:", p.evaluate("() => { const s = document.querySelector('main select'); return s ? s.value + ' | ' + [...s.options].map(o => o.value).join(',') : 'kein select'; }"))
print("vorher:", p.evaluate("""() => Object.fromEntries(['firstName','lastName','deliveryStreet','deliveryStreetNumber','deliveryFormattedLocation','phone'].map(n => [n, (document.querySelector('[name="'+n+'"]')||{}).value || '']))"""))
h = sc.HifiCheckout(lambda: ctx, print, lambda *a, **k: None)
prof = {"vorname": "Max", "nachname": "Mustermann", "strasse": "Musterstrasse", "hausnummer": "12",
        "plz": "1234", "ort": "Musterstadt", "land": "LU", "telefon": "+352621123456"}
print("fill ok:", h._fill_address(p, prof, time.time()))
print("nachher:", p.evaluate("""() => Object.fromEntries(['firstName','lastName','deliveryStreet','deliveryStreetNumber','deliveryFormattedLocation','phone'].map(n => [n, (document.querySelector('[name="'+n+'"]')||{}).value || '']))"""))
print("select2:", p.evaluate("() => (document.querySelector('main select')||{}).value"))
print("dis:", h._submit_disabled(p))
print("err:", p.evaluate(sc.JS_FORM_ERRORS))
print("html:", p.evaluate("""() => { const f = document.querySelector('[name=firstName]'); const box = f && f.closest('form, main'); return box ? box.innerText.replace(/\\n+/g, ' | ').slice(0, 400) : '-'; }"""))
pool.stop()
