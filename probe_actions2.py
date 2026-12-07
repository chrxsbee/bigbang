import re
from playwright.sync_api import sync_playwright
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
WANT = ("addMultipleProductsToCart", "removeProductFromCart", "removeEntryFromCart")
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    ctx = br.new_context(locale="de-LU", user_agent=UA)
    p = ctx.new_page()
    p.goto("https://www.hifi.lu/de/einkaufskorb", wait_until="commit", timeout=45000)
    p.wait_for_timeout(4000)
    html = p.content()
    srcs = sorted(set(re.findall(r'/_next/static/[^"\\\s]+\.js', html)))
    for s in srcs[:80]:
        try:
            js = p.evaluate("async u => (await fetch(u)).text()", s)
        except Exception:
            continue
        for w in WANT:
            for m in re.finditer(w, js):
                seg = js[max(0, m.start() - 260):m.start() + 260]
                if "createServerReference" in seg:
                    continue
                print("==", w, "in", s.split("/")[-1])
                print(seg.replace("\n", " ")[:520])
                print()
    br.close()
