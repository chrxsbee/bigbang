"""Alle Server-Action-Hashes aus den Build-Chunks ziehen (ohne Login, fetch im Seitenkontext)."""
import re, json
from playwright.sync_api import sync_playwright

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto("https://www.hifi.lu/de/einkaufskorb", wait_until="commit", timeout=45000)
    p.wait_for_timeout(3000)
    srcs = re.findall(r'src="(/_next/static/[^"]+\.js)"', p.content())
    found = {}
    for s in srcs:
        try:
            js = p.evaluate("async (u) => (await fetch(u)).text()", s)
        except Exception:
            continue
        for m in re.finditer(r'createServerReference\)\("([0-9a-f]{20,})"[^)]*?"([A-Za-z]+)"', js):
            found.setdefault(m.group(2), m.group(1))
    print(json.dumps(found, indent=1))
    br.close()
