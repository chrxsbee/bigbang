"""Repro 4: POST mit leerem _csrf (nach Produktseite) – nimmt die API das an?"""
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
p.wait_for_timeout(2500)
for label, tok in (("leer", ""),):
    r = ctx.request.post("https://api.hifi.lu/authorizationserver/login",
                         form={"_csrf": tok, "username": "konto1@example.com", "password": "geheim1"},
                         max_redirects=10, timeout=25000)
    print(label, r.status, r.url)
# und einmal Token über die API-Seite selbst holen
r2 = ctx.request.get("https://api.hifi.lu/authorizationserver/login", timeout=20000)
print("API-GET:", r2.status, len(r2.text()), "csrf drin:", "_csrf" in r2.text())
pool.stop()
