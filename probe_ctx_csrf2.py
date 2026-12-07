"""Repro: Login-Token nach Produktseite (realer Ablauf) – warum bleibt das Formular leer?"""
import time
import backend

pool = backend.Pool(workers=1, headless=True, log=lambda m: print(m))
pool.start()
time.sleep(0.5)
w = pool.workers[0]
w._key = ("cart-profile-konto1", "")
ctx = w.get_ctx()
p = ctx.pages[0] if ctx.pages else ctx.new_page()
p.goto("https://www.hifi.lu/de/p/B1166895-switch-oled-konsole-weiss", wait_until="commit", timeout=45000)
p.wait_for_timeout(1500)
p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
t0 = time.time()
for i in range(40):
    try:
        tok = p.evaluate("() => { const i = document.querySelector(\"form[action*='authorizationserver/login'] input[name=_csrf]\"); return i ? i.value : ''; }")
        exc = ""
    except Exception as e:  # noqa: BLE001
        tok, exc = "", str(e).splitlines()[0][:50]
    if i % 5 == 0 or tok:
        print(f"{time.time() - t0:4.1f}s url={p.url[:70]} tok={tok[:12]} exc={exc}")
    if tok:
        break
    p.wait_for_timeout(100)
print("forms:", p.evaluate("() => document.querySelectorAll('form').length"))
pool.stop()
