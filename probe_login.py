"""Login-Formular ansehen: Felder, Action, _csrf – für einen reinen HTTP-Login ohne Seitenrender."""
import re
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
H = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
     "Accept-Language": "de-LU,de;q=0.9,en;q=0.8", "Upgrade-Insecure-Requests": "1",
     "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none",
     "Sec-Fetch-User": "?1"}
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    r = p.request.get("https://www.hifi.lu/de/anmeldung", timeout=30000, headers=H)
    html = r.text()
    print("status", r.status, "len", len(html))
    for m in re.finditer(r"<form[^>]*>", html):
        print("FORM:", m.group(0)[:300])
    for m in re.finditer(r"<input[^>]*>", html):
        print("IN:", m.group(0)[:200])
    print("csrf:", re.findall(r'name="_csrf"[^>]*value="([^"]+)"', html)[:2])
    br.close()
