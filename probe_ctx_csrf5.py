"""Repro 5: Token-Beschaffung nach Produktseite – Varianten (2. Aufruf, Cookies löschen, neuer Tab)."""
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

JS = "() => { const i = document.querySelector(\"form[action*='authorizationserver/login'] input[name=_csrf]\"); return i ? i.value : ''; }"


def tok_after(page, secs=4.0):
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            t = page.evaluate(JS)
        except Exception:  # noqa: BLE001
            t = ""
        if t:
            return t, round(time.time() - t0, 1)
        page.wait_for_timeout(100)
    return "", secs


p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
print("1. Aufruf:", tok_after(p))
p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
print("2. Aufruf:", tok_after(p))
p2 = ctx.new_page()
p2.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
print("neuer Tab:", tok_after(p2))
for c in ctx.cookies():
    if c["name"] in ("oauth_code_verifier", "oauth_callback_url", "oauth_pkce_expires_at", "checkout_auth"):
        ctx.clear_cookies(name=c["name"])
p3 = ctx.new_page()
p3.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
print("ohne oauth-Cookies:", tok_after(p3))
pool.stop()
