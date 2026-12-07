import json
from playwright.sync_api import sync_playwright
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
P = "https://www.hifi.lu/de/p/B1166895-switch-oled-konsole-weiss"
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    seen = []
    p.on("request", lambda r: seen.append((r.url, dict(r.headers), r.post_data)) if r.method == "POST" else None)
    p.goto(P, wait_until="commit", timeout=45000)
    p.wait_for_selector("main button:has-text('Jetzt kaufen')", timeout=25000)
    p.wait_for_timeout(3000)
    try:
        p.locator("#tc-privacy-wrapper button:has-text('Alle Cookies akzeptieren')").first.click(timeout=4000)
        print("consent clicked")
    except Exception as e:
        print("consent fail", str(e).splitlines()[0][:60])
    p.evaluate("() => { const o=document.querySelector('#privacy-overlay'); if(o){o.style.display='none';o.style.pointerEvents='none';} }")
    p.wait_for_timeout(500)
    p.locator("main button:has-text('Jetzt kaufen')").first.click(timeout=8000)
    p.wait_for_timeout(5000)
    for u, h, b in seen:
        print("URL", u)
        print("HDR", json.dumps({k: v for k, v in h.items() if k.lower() in ("next-action", "content-type", "accept", "next-router-state-tree")})[:900])
        print("BODY", (b or "")[:300])
    print("count", len(seen))
    br.close()
