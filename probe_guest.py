"""Probe: /de/bestellen/lieferadresse ohne Login – was steht da?"""
import time
import backend

pool = backend.Pool(workers=1, headless=True, log=lambda m: None)
pool.start()
time.sleep(0.5)
w = pool.workers[0]
w._key = ("cart-profile-guest", "")
ctx = w.get_ctx()
p = ctx.pages[0] if ctx.pages else ctx.new_page()
p.goto("https://www.hifi.lu/de/p/B1166895-switch-oled-konsole-weiss", wait_until="commit", timeout=45000)
p.wait_for_timeout(1200)
p.locator("main button:has-text('Jetzt kaufen')").first.click(timeout=8000)
p.wait_for_timeout(2500)
p.goto("https://www.hifi.lu/de/bestellen/lieferadresse", wait_until="commit", timeout=45000)
p.wait_for_timeout(4000)
print("URL:", p.url)
try:
    print("inputs:", p.evaluate("() => [...document.querySelectorAll('main input')].map(i => i.name || i.type).slice(0, 20)"))
    print("text:", p.evaluate("() => document.querySelector('main').innerText.slice(0, 400).replace(/\\n+/g, ' | ')"))
except Exception as e:  # noqa: BLE001
    print("EXC", str(e).splitlines()[0][:80], p.url)
pool.stop()
