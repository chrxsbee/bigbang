"""Checkout-Routen (/bestellen/*) nach Server-Actions absuchen – Ziel: Adresse/Versand/Zahlung per POST."""
import re, json
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
ROUTES = ["https://www.hifi.lu/de/bestellen/lieferadresse", "https://www.hifi.lu/de/bestellen/zahlung",
          "https://www.hifi.lu/de/bestellen/uebersicht"]

with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    for r in ROUTES:
        p.goto(r, wait_until="commit", timeout=45000)
        p.wait_for_timeout(4000)
        print("==", r, "→", (p.url or "")[:90])
        res = p.evaluate("() => performance.getEntriesByType('resource').map(e => e.name).filter(n => n.includes('/_next/'))")
        found = {}
        for s in res:
            if not s.endswith(".js"):
                continue
            try:
                js = p.evaluate("async (u) => (await fetch(u)).text()", s)
            except Exception:
                continue
            for m in re.finditer(r'createServerReference\)\("([0-9a-f]{20,})"[^)]*?"([A-Za-z]+)"', js):
                found.setdefault(m.group(2), m.group(1))
        print("  chunks", len(res), "actions", len(found))
        print(" ", json.dumps({k: v for k, v in found.items() if re.search(r"(?i)address|shipping|payment|order|delivery|submit|save|set", k)}, indent=1))
    br.close()
