"""Fehlermeldung beim hifi.lu-Login finden: DOM nach Submit inspizieren."""
import time
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
JS = """() => {
  const out = [];
  document.querySelectorAll('[role=alert], [class*=error], [class*=Error], [class*=alert], [aria-live]').forEach(e => {
    const t = (e.innerText || '').trim();
    if (t) out.push(e.tagName + '.' + e.className.toString().slice(0, 60) + ' :: ' + t.slice(0, 160));
  });
  const f = document.querySelector("form[action*='authorizationserver/login']");
  if (f) out.push('FORM_HTML :: ' + f.outerHTML.replace(/\\s+/g, ' ').slice(0, 900));
  return out;
}"""
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto("https://www.hifi.lu/de/anmeldung", wait_until="commit", timeout=45000)
    f = p.locator("form[action*='authorizationserver/login']").first
    f.wait_for(state="visible", timeout=20000)
    f.locator("input[type=text], input[type=email]").first.fill("konto1@example.com")
    f.locator("input[name=password]").fill("geheim1")
    f.evaluate("(f, e) => { const u = f.querySelector('input[name=username]'); if (u && !u.value) u.value = e; }", "konto1@example.com")
    f.evaluate("f => f.requestSubmit ? f.requestSubmit() : f.submit()")
    p.wait_for_timeout(7000)
    print("URL:", p.url)
    for line in p.evaluate(JS):
        print("-", line)
    br.close()
