"""Repro: _csrf-Token im Backend-Kontext (persistentes Profil, Route-Blocking)."""
import time
import backend

pool = backend.Pool(workers=1, headless=True, log=lambda m: print(m))
pool.start()
time.sleep(0.5)
w = pool.workers[0]
w._key = ("cart-profile-konto1", "")
ctx = w.get_ctx()
p = ctx.pages[0] if ctx.pages else ctx.new_page()
p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
t0 = time.time()
for i in range(60):
    try:
        tok = p.evaluate("() => { const i = document.querySelector(\"form[action*='authorizationserver/login'] input[name=_csrf]\"); return i ? i.value : ''; }")
    except Exception as e:  # noqa: BLE001
        tok = "EXC " + str(e).splitlines()[0][:40]
    if i % 8 == 0 or (tok and not tok.startswith("EXC")):
        n = p.evaluate("() => document.querySelectorAll('form').length")
        print(f"{time.time() - t0:4.1f}s tok={tok[:20]} forms={n}")
    if tok and not tok.startswith("EXC"):
        break
    p.wait_for_timeout(100)
print("scripts:", p.evaluate("() => document.querySelectorAll('script[src]').length"))
print("url:", p.url)
pool.stop()
