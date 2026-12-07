#!/usr/bin/env python3
"""
PS5 Restock Monitor (Slowenien & Co.)

- Prüft in Intervallen Produktseiten auf Verfügbarkeit
- Erkennung: 1) JSON-LD / Meta-Tags, 2) Textmuster (SI/HR/DE/EN), 3) LLM via OpenRouter als Fallback
- Alerts per Discord-Webhook bei Statuswechsel (+ optional Re-Alert, solange verfügbar)
- Zustand in state.json, damit nach Neustart nicht doppelt gemeldet wird
"""

import json
import os
import threading
import random
import re
import sys
import time
import html as htmllib
from datetime import datetime, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).with_name(".env"))
except ImportError:
    pass

# --- HTTP: curl_cffi (Browser-Impersonation) bevorzugt, sonst requests ---
try:
    from curl_cffi import requests as http
    IMPERSONATE = True
except ImportError:
    import requests as http
    IMPERSONATE = False

BASE = Path(__file__).parent
SITES_FILE = BASE / "sites.json"
STATE_FILE = BASE / "state.json"
LOG_FILE = BASE / "monitor.log"
PROFILE_SUFFIX = ""
SITES_FILES = []
if "--sites" in sys.argv:   # priv.huncho: Shop-Monitor(e) parallel zum Big-Bang-Bot; mehrere Dateien mit Komma = All-in
    SITES_FILES = [BASE / f for f in sys.argv[sys.argv.index("--sites") + 1].split(",") if f.strip()]
    SITES_FILE = SITES_FILES[0]
    _tag = sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else SITES_FILE.stem
    STATE_FILE = BASE / f"state-{_tag}.json"
    PROFILE_SUFFIX = "-" + _tag

OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "deepseek/deepseek-chat-v3-0324")
DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK", "")
INTERVAL = int(os.getenv("CHECK_INTERVAL", "25"))          # Sekunden zwischen Runden
JITTER = int(os.getenv("CHECK_JITTER", "5"))              # +/- Zufall, wirkt natürlicher
REALERT_MIN = int(os.getenv("REALERT_MINUTES", "10"))      # Re-Alert solange auf Lager (0 = aus)
MENTION = os.getenv("DISCORD_MENTION", "@everyone")        # "" für keine Erwähnung
LLM_MODE = os.getenv("LLM_MODE", "fallback")               # fallback | always | off
LLM_MIN_GAP = int(os.getenv("LLM_MIN_GAP_MIN", "10")) * 60  # LLM pro Seite höchstens alle N Minuten

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "sl-SI,sl;q=0.9,en;q=0.7,de;q=0.6",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

# Textmuster. STRONG = eindeutige Lagerangabe, WEAK = nur Warenkorb-Button (kann auch bei Zubehör stehen)
OUT_STRONG = [
    # Slowenisch / Kroatisch
    r"ni na zalogi", r"trenutno ni na voljo", r"ni na voljo", r"razprodano", r"obvesti me",
    r"nije dostupno", r"nema na zalihi", r"rasprodano",
    # Tschechisch / Slowakisch
    r"nen[ií] skladem", r"nie je skladom", r"nie je na sklade", r"nedostupn[éy]", r"vyprod[áa]no", r"vypredan[ée]",
    r"ji[žz] nen[ií] v prodeji", r"u[žz] sa nepred[áa]va", r"ni ve[čc] v prodaji", r"hl[ií]dat dostupnost", r"sledova[ťt] dostupnos[ťt]", r"kdy bude\?", r"kedy bude\?",
    r"do[čc]asn[ěe] nedostupn", r"moment[áa]ln[ěe] nedostupn", r"p[řr]edobjedn[áa]vka", r"predobjedn[áa]vka",
    r"len na predajni", r"iba na predajni", r"dostupn[ée] (len |iba )?na predajni", r"pouze na prodejn", r"jen na prodejn",
    r"online nedostupn", r"nedostupn[ée] online", r"e-shop nedostupn", r"samo v trgovini", r"le v trgovini",
    # Spanisch
    r"\bagotado\b", r"no disponible", r"sin stock", r"fuera de stock", r"av[ií]same", r"pr[óo]ximamente",
    r"temporalmente sin existencias", r"sin existencias", r"\breservar\b", r"preventa", r"no hay stock",
    # Deutsch / Englisch
    r"nicht verfügbar", r"ausverkauft", r"nicht lieferbar", r"derzeit nicht",
    r"out of stock", r"sold out", r"currently unavailable", r"notify me",
    # strukturierte Angaben im HTML
    r"schema\.org/(OutOfStock|SoldOut|Discontinued|PreOrder|BackOrder)",
    r'"availability"\s*:\s*"?(OutOfStock|SoldOut|out_of_stock|outofstock)',
]
IN_STRONG = [
    r"\bna zalogi\b", r"takoj na voljo", r"\bna voljo\b",
    r"\bdostupno\b", r"\bna zalihi\b",
    r"\bskladem\b", r"\bskladom\b", r"\bna sklade\b", r"ihned k odesl[áa]n[ií]", r"ihne[ďd] k odoslaniu",
    r"ihned k dod[áa]n[ií]", r"ihne[ďd] k dodaniu",
    r"sofort lieferbar", r"auf lager", r"\bin stock\b",
    r"\ben stock\b", r"disponible online", r"disponible para env[ií]o", r"rec[ií]belo ma[ñn]ana",
    r"schema\.org/InStock", r"schema\.org/LimitedAvailability",
    r'"availability"\s*:\s*"?(InStock|in_stock|instock)',
]
IN_WEAK = [
    # Slowenisch / Kroatisch
    r"dodaj v ko[šs]arico", r"kupi zdaj", r"kupi takoj", r"dodaj u ko[šs]aricu", 
    # Tschechisch / Slowakisch
    r"p[řr]idat do ko[šs][ií]ku", r"vlo[žz]it do ko[šs][ií]ku", r"koupit nyn[ií]",
    r"prida[ťt] do ko[šs][ií]ka", r"vlo[žz]i[ťt] do ko[šs][ií]ka", r"k[úu]pi[ťt] teraz",
    # Spanisch
    r"a[ñn]adir a la cesta", r"a[ñn]adir al carrito", r"a[ñn]adir a mi cesta", r"comprar ahora", r"comprar ya",
    # Deutsch / Englisch
    r"in den warenkorb", r"jetzt kaufen", r"add to cart", r"add to basket", r"buy now",
]


_log_lock = threading.Lock()


def log(msg):
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    with _log_lock:
        print(line, flush=True)
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- Fetch
FINGERPRINTS = ["chrome", "safari", "chrome120", "safari17_0", "edge101"]


def fetch_http(url):
    # Cache-Buster, damit CDN/Proxy keine alte Seite liefert
    busted = url  # Cache-Control: no-cache im Header reicht; Zufalls-Parameter wirken wie ein Bot
    code, body = None, ""
    for attempt, fp in enumerate(random.sample(FINGERPRINTS, 3)):
        kwargs = dict(headers=HEADERS, timeout=25, allow_redirects=True)
        if IMPERSONATE:
            kwargs["impersonate"] = fp
        try:
            r = http.get(busted, **kwargs)
            code, body = r.status_code, r.text
        except Exception as e:  # noqa: BLE001
            code, body = None, str(e)
            if attempt == 2:
                raise
        if code == 200 and len(body) > 20000:
            return code, body
        time.sleep(random.uniform(2, 5))  # kurze Pause, dann mit anderem Fingerprint erneut
    return code, body


_pw = None
_contexts = {}


def _get_browser(headless=False):
    """Persistentes Chrome-Profil je Modus (./browser-profile[-headless]). Patchright umgeht Automation-Erkennung."""
    global _pw
    if headless in _contexts:
        return _contexts[headless]
    try:
        from patchright.sync_api import sync_playwright
        log("  Browser: patchright" + (" (headless)" if headless else ""))
    except ImportError:
        from playwright.sync_api import sync_playwright
        log("  Browser: playwright (ohne patchright – Cloudflare kann blocken)")
    if _pw is None:
        _pw = sync_playwright().start()
    profile = str(BASE / (("browser-profile-headless" if headless else "browser-profile") + PROFILE_SUFFIX))
    kwargs = dict(headless=headless, no_viewport=not headless, locale="sk-SK")
    if headless:
        kwargs["viewport"] = {"width": 1366, "height": 900}
        kwargs["user_agent"] = UA
    try:
        ctx = _pw.chromium.launch_persistent_context(profile, channel="chrome", **kwargs)
    except Exception:  # noqa: BLE001 – kein Chrome installiert → Chromium von Playwright
        ctx = _pw.chromium.launch_persistent_context(profile, **kwargs)
    _contexts[headless] = ctx
    return ctx


def _is_challenge(html_src):
    low = html_src.lower()
    return any(k in low for k in ("confirm you are human", "just a moment", "len chvíľu", "cf-challenge",
                                  "challenge-platform", "turnstile"))


_last_page = [None]
BACKEND = None   # backend.Pool, wenn mit --backend gestartet: Checkouts laufen headless im Hintergrund


def _bg_notify(**kw):   # Discord im Hintergrund – blockiert den Checkout nicht
    threading.Thread(target=discord, kwargs=kw, daemon=True).start()


def fetch_browser(url, wait_ms=4000, headless=False, solve_challenge=False, wait_for=None):
    ctx = _get_browser(headless)
    busy = getattr(sys.modules.get("shopcheckout"), "BUSY", set())
    page = next((p for p in ctx.pages if p not in busy and not p.is_closed()), None) or ctx.new_page()
    _last_page[0] = page
    resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
    if wait_for:
        try:
            page.wait_for_selector(wait_for, state="attached", timeout=15000)
            page.wait_for_timeout(800)
        except Exception:  # noqa: BLE001
            page.wait_for_timeout(wait_ms)
    else:
        page.wait_for_timeout(wait_ms)
    html_src = page.content()
    if _is_challenge(html_src) and not solve_challenge:
        # Cloudflare lässt manche Challenges von allein durch – kurz warten, sonst aufgeben (kein Captcha-Klicken)
        page.wait_for_timeout(6000)
        html_src = page.content()
        if _is_challenge(html_src):
            return 403, html_src
    if _is_challenge(html_src):
        log("  ⚠️ Cloudflare-Challenge – bitte im Browserfenster lösen (warte bis zu 90 s)")
        for _ in range(45):
            page.wait_for_timeout(2000)
            html_src = page.content()
            if not _is_challenge(html_src):
                log("  ✅ Challenge gelöst")
                page.wait_for_timeout(wait_ms)
                html_src = page.content()
                break
    # JS-Hülle (z.B. NAY/Datart Anti-Bot-Script): nachladen lassen, bis echter Inhalt da ist
    for _ in range(10):
        if len(html_src) > 30000 or _is_challenge(html_src):
            break
        page.wait_for_timeout(2000)
        html_src = page.content()
    status = resp.status if resp else 200
    if status == 403 and not _is_challenge(html_src):
        status = 200  # nach gelöster Challenge ist der Inhalt da
    return status, html_src


_inpage = {}


def _headless_default():
    """Mit --backend läuft der Monitor ohne Fenster (Checkouts laufen sowieso im Hintergrund-Pool)."""
    return BACKEND is not None or os.getenv("BB_HEADLESS", "1") == "0"


def fetch_inpage(url, site):
    """Holt die Produktseite per fetch() aus einem offenen Tab des Shops (gleiche Sitzung wie ein normaler Besuch).
    Lädt nur den Quelltext – keine Bilder/Skripte – und ist darum viel leichter als ein kompletter Seitenaufruf."""
    ctx = _get_browser(site.get("headless", _headless_default()))
    origin = "/".join(url.split("/")[:3]) + "/"
    page = _inpage.get(origin)
    if page is None or page.is_closed():
        page = ctx.new_page()
        page.goto(origin, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2500)
        _inpage[origin] = page
    r = page.evaluate(r"""async (u) => {
        try { const r = await fetch(u, {credentials: 'include', cache: 'no-store'});
              const t = await r.text();
              if (t.length < 60000) return {st: r.status, t: t};   // kurze Seite (Fehler/Bot-Prüfung) komplett
              // große Produktseite: nur das Nötige zurückgeben (JSON-LD + Kaufbereich-Marker) statt ~1 MB
              const ld = (t.match(/<script[^>]*application\/ld\+json[^>]*>[\s\S]*?<\/script>/gi) || []).join('\n');
              const marks = ['offer-unavailable', 'offer-available', 'add-to-cart-button', 'chwilowo niedostępny', 'ODBIERZ W SKLEPIE']
                  .filter(m => t.includes(m)).map(m => '<i class="' + m + '"></i>').join('');
              // El Corte Inglés: Produktstatus + Beschriftung des Haupt-Warenkorb-Buttons
              const eci = [(t.match(/"_status"\s*:\s*"[A-Z_]+"/) || [''])[0],
                           (t.match(/aria-label="[^"]*"\s+id="add_to_cart_main_button"/) || [''])[0]].join(' ');
              return {st: r.status, t: '<html><head>' + ld + '</head><body>' + marks + '<pre>' + eci + '</pre></body></html>' + ' '.repeat(600)}; }
        catch (e) { return {st: 0, t: String(e)}; } }""", url)
    st, body = int(r.get("st") or 0), r.get("t") or ""
    if st in (0, 403, 429) or _is_challenge(body):
        _inpage.pop(origin, None)   # nächste Runde: Startseite neu laden (z.B. nach Bot-Prüfung)
        try:
            page.close()
        except Exception:  # noqa: BLE001
            pass
    return st, body


def fetch(url, site=None):
    if site and site.get("api") in ("mediaexpert", "eci"):
        return fetch_inpage(url, site)
    if site and site.get("fetch") == "browser":
        return fetch_browser(url, site.get("wait_ms", 4000), site.get("headless", False),
                             site.get("solve_challenge", False), site.get("wait_for"))
    return fetch_http(url)


# ---------------------------------------------------------------- Parsing
def visible_text(page_html):
    t = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>", " ", page_html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = htmllib.unescape(t)
    return re.sub(r"\s+", " ", t).strip()


def jsonld_offers(page_html):
    """Gibt (availability, price, title) aus JSON-LD zurück, falls vorhanden."""
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page_html, flags=re.S | re.I):
        raw = m.group(1).strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                if "@graph" in node:
                    stack.extend(node["@graph"])
                offers = node.get("offers")
                if offers:
                    offers = offers if isinstance(offers, list) else [offers]
                    for o in offers:
                        if isinstance(o, dict) and "availability" in o:
                            return (str(o.get("availability")), o.get("price") or o.get("lowPrice"),
                                    node.get("name"))
                for v in node.values():
                    if isinstance(v, (dict, list)):
                        stack.append(v)
            elif isinstance(node, list):
                stack.extend(node)
    # product:availability Meta-Tag (OpenGraph)
    m = re.search(r'<meta[^>]+property=["\']product:availability["\'][^>]+content=["\']([^"\']+)', page_html, re.I)
    if m:
        price = re.search(r'<meta[^>]+property=["\']product:price:amount["\'][^>]+content=["\']([^"\']+)', page_html, re.I)
        return (m.group(1), price.group(1) if price else None, None)
    return None


def find_price(text):
    """Erster plausibler Konsolenpreis: 300–1200 € oder 8 000–35 000 Kč."""
    for m in re.finditer(r"(\d{3,4}(?:[.,]\d{2})?)\s*€|€\s*(\d{3,4}(?:[.,]\d{2})?)", text):
        v = float((m.group(1) or m.group(2)).replace(",", "."))
        if 300 <= v <= 1200:
            return f"{v:.2f} €"
    for m in re.finditer(r"(\d{1,2}[ \u00a0]?\d{3})(?:[.,]\d{2})?\s*K[čc]", text):
        v = int(m.group(1).replace(" ", "").replace("\u00a0", ""))
        if 8000 <= v <= 35000:
            return f"{v:,} Kč".replace(",", " ")
    return None


def heuristic(page_html, text, site=None):
    """Rückgabe: (in_stock: bool|None, price, reason)"""
    site = site or {}
    ld = jsonld_offers(page_html)
    if ld and not site.get("ignore_jsonld"):
        avail, price, _ = ld
        a = avail.lower()
        if any(k in a for k in ("instock", "in_stock", "limitedavailability", "onlineonly")):
            return True, price or find_price(text), f"jsonld:{avail}"
        if any(k in a for k in ("outofstock", "soldout", "discontinued", "preorder", "backorder", "out_of_stock")):
            return False, price or find_price(text), f"jsonld:{avail}"
    low = text.lower()
    # Nur den Kopf der Seite werten (Hauptprodukt), nicht Zubehör-Listen weiter unten
    head = low[: site.get("head_chars", 4000)]
    out_p = site.get("out_patterns", []) + OUT_STRONG
    in_p = site.get("in_patterns", []) + IN_STRONG
    def first_hit(patterns, s):
        best = None
        for p in patterns:
            m = re.search(p, s)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), p)
        return best
    out_hit = first_hit(out_p, head)
    # Negierte Stellen ausblenden, damit "není skladem" nicht als "skladem" zählt
    cleaned = re.sub(r"(dodan[oa]? v ko[šs]aric\w*|dodan[oa]? u ko[šs]aric\w*|p[řr]id[áa]n[oa]? do ko[šs][ií]ku|"
                     r"pridan[ýé]? do ko[šs][ií]ka|a[ñn]adido a (la cesta|tu cesta|el carrito)|"
                     r"zum warenkorb hinzugef[üu]gt|added to (cart|basket))", " ", head)
    for p in out_p:
        cleaned = re.sub(p, lambda mm: " " * len(mm.group(0)), cleaned)
    in_hit = first_hit(in_p, cleaned)
    weak_hits = [p for p in IN_WEAK if re.search(p, cleaned)]
    price = find_price(text)
    out_hits = [out_hit] if out_hit else []
    in_hits = [in_hit] if in_hit else []
    # Die zuerst genannte Lagerangabe gehört zum Hauptprodukt (Zubehör kommt später)
    if out_hit and in_hit:
        return (False, price, f"text-out-first:{out_hit[1]}") if out_hit[0] < in_hit[0] \
            else (True, price, f"text-in-first:{in_hit[1]}")
    if out_hit:
        return False, price, f"text-out:{out_hit[1]}"
    if in_hit:
        return True, price, f"text-in:{in_hit[1]}"
    if not out_hits and not in_hits and weak_hits and site.get("trust_cart_button", True):
        return True, price, f"cart-button:{weak_hits[0]}"
    return None, price, f"ambiguous(in={len(in_hits)},out={len(out_hits)},weak={len(weak_hits)})"


# ---------------------------------------------------------------- LLM (OpenRouter)
def llm_check(url, text):
    if not OPENROUTER_KEY or LLM_MODE == "off":
        return None
    snippet = text[:4500]
    prompt = (
        "You analyse an e-commerce product page (often Slovenian, Croatian, German or English). "
        "Decide whether the product can be bought RIGHT NOW (add-to-cart possible, marked as in stock). "
        "'Obvesti me' / 'Ni na zalogi' / 'Razprodano' / 'Nie je skladom' / 'Pre-order' / 'notify me' mean NOT in stock. "
        "Store-pickup-only ('len na predajni', 'osobný odber', 'dostupné na predajni', 'rezervovať') is NOT in stock. "
        "A mere add-to-cart / compare / reserve button is NOT sufficient evidence; require an explicit online stock "
        "statement such as 'Skladom', 'Na sklade', 'Ihneď k odoslaniu', 'Na zalogi', 'Skladem'. If unsure, in_stock=false with low confidence. "
        "Reply ONLY with compact JSON: "
        '{"in_stock": true|false, "price": "<number or null>", "confidence": 0-1, "reason": "<short>"}\n\n'
        f"URL: {url}\n\nPAGE TEXT:\n{snippet}"
    )
    try:
        r = http.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENROUTER_KEY}",
                     "Content-Type": "application/json",
                     "HTTP-Referer": "https://github.com/chrxsbee/bigbang",
                     "X-Title": "PS5 Restock Monitor"},
            json={"model": OPENROUTER_MODEL,
                  "messages": [{"role": "user", "content": prompt}],
                  "temperature": 0,
                  "max_tokens": 120},
            timeout=60,
        )
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.S)
        out = json.loads(m.group(0))
        p = out.get("price")
        return bool(out.get("in_stock")), (str(p) if p else None), float(out.get("confidence", 0.5)), out.get("reason", "")
    except Exception as e:  # noqa: BLE001
        log(f"  LLM-Fehler: {e} / {str(locals().get('data', ''))[:160]}")
        return None


# ---------------------------------------------------------------- Discord
def discord(content=None, embed=None):
    if not DISCORD_WEBHOOK:
        log("  Kein DISCORD_WEBHOOK gesetzt")
        return
    payload = {"username": os.getenv("BOT_NAME", "priv.huncho")}
    if content:
        payload["content"] = content
    if embed:
        payload["embeds"] = [embed]
    try:
        r = http.post(DISCORD_WEBHOOK, json=payload, timeout=15)
        if r.status_code >= 300:
            log(f"  Discord {r.status_code}: {r.text[:200]}")
    except Exception as e:  # noqa: BLE001
        log(f"  Discord-Fehler: {e}")


def alert_in_stock(site, price, reason, repeat=False):
    embed = {
        "author": {"name": "priv.huncho"},
        "title": ("Still in Stock" if repeat else "Restock Detected 🟢"),
        "url": site["url"],
        "color": 0x2ECC71,
        "fields": [
            {"name": "Site", "value": site.get("shop", site["url"].split("/")[2]), "inline": True},
            {"name": "Product", "value": site["name"], "inline": True},
            {"name": "Price", "value": f"{price} {site.get('currency', '€')}" if price else "–", "inline": True},
            {"name": "Info", "value": str(reason)[:200], "inline": False},
        ],
        "footer": {"text": "priv.huncho"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    discord(content=(MENTION or None) if not repeat else None, embed=embed)


def alert_out_of_stock(site):
    discord(embed={"author": {"name": "priv.huncho"}, "title": "Out of Stock 🔴", "url": site["url"], "color": 0xE74C3C,
                   "fields": [{"name": "Product", "value": site["name"], "inline": True}],
                   "footer": {"text": "priv.huncho"}, "timestamp": datetime.now(timezone.utc).isoformat()})


# ---------------------------------------------------------------- Check
BIGBANG_API = "https://www.bigbang.si/api/nuxtapi/catalog/products/"
BIGBANG_FIELDS = ["id", "code", "title", "is_available", "available_qty", "shopping_cart_code", "status",
                  "price_custom", "url_without_domain"]


def bigbang_lookup(code):
    """Fragt Big Bangs Produkt-Schnittstelle ab. Rückgabe: dict | None (= Produkt nicht gelistet/inaktiv)."""
    kwargs = dict(headers={**HEADERS, "Content-Type": "application/json", "Accept": "application/json",
                           "Origin": "https://www.bigbang.si", "Referer": "https://www.bigbang.si/"},
                  json={"code": [code], "only_available": False, "limit": 5, "response_fields": BIGBANG_FIELDS},
                  timeout=20)
    if IMPERSONATE:
        kwargs["impersonate"] = "chrome"
    r = http.post(BIGBANG_API, **kwargs)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    items = (r.json().get("data") or {}).get("items") or []
    return next((i for i in items if str(i.get("code")) == str(code)), None)


def bigbang_lookup_id(pid):
    """Big-Bang-Produkt über die interne Produkt-ID suchen."""
    kwargs = dict(headers={**HEADERS, "Content-Type": "application/json", "Accept": "application/json",
                           "Origin": "https://www.bigbang.si", "Referer": "https://www.bigbang.si/"},
                  json={"id": [str(pid)], "only_available": False, "limit": 5, "response_fields": BIGBANG_FIELDS},
                  timeout=20)
    if IMPERSONATE:
        kwargs["impersonate"] = "chrome"
    r = http.post(BIGBANG_API, **kwargs)
    items = (r.json().get("data") or {}).get("items") or []
    return next((i for i in items if str(i.get("id")) == str(pid)), None)


def _apply_result(site, st, in_stock, price, reason):
    prev = st["in_stock"]
    now = time.time()
    log(f"  {site['name']}: {'IN STOCK' if in_stock else 'out'} | {price} | {reason}")

    def _price_num(p):
        try:
            return float(str(p).replace("€", "").replace("Kč", "").replace("\u00a0", "").replace(" ", "").replace(",", "."))
        except (TypeError, ValueError):
            return None
    muted = site.get("notify") is False
    if in_stock and site.get("max_price") is not None:
        pn = _price_num(price)
        if pn is not None and pn > site["max_price"]:
            muted = True  # verfügbar, aber zu teuer → nur loggen
    if muted and in_stock:
        if prev is not True:
            log(f"  (stumm) {site['name']} verfügbar für {price} – kein Ping (Preisgrenze/notify aus)")
        st["in_stock"] = in_stock
        st["price"] = price
        st["reason"] = reason
        return
    if in_stock and prev is not True:
        if site.get("open_in_browser") and sys.platform == "darwin":
            import subprocess
            try:
                subprocess.Popen(["open", "-a", "Google Chrome", site["url"]])
            except Exception:  # noqa: BLE001
                subprocess.Popen(["open", site["url"]])
        if site.get("auto_cart"):
            import autocart
            autocart.trigger(site)   # zuerst carten, dann Alert
        if site.get("api") == "hifi" and str(site.get("checkout", "0")) in ("dry", "1"):
            if BACKEND is not None:   # Hintergrund-Pool: Monitor bleibt frei, Checkout läuft im Worker
                BACKEND.submit(site)
            else:
                try:
                    import shopcheckout
                    shopcheckout.trigger(site, _last_page[0], lambda: _get_browser(site.get("headless", False)), log, _bg_notify)
                except Exception as e:  # noqa: BLE001
                    log(f"  ❌ Checkout-Fehler {site['name']}: {e}")
        alert_in_stock(site, price, reason)
        st["last_alert"] = now
    elif in_stock and REALERT_MIN and now - st["last_alert"] > REALERT_MIN * 60:
        alert_in_stock(site, price, reason, repeat=not site.get("priority"))
        st["last_alert"] = now
    elif not in_stock and prev is True and site.get("notify") is not False:
        alert_out_of_stock(site)
    st["in_stock"] = in_stock
    st["price"] = price
    st["reason"] = reason


HIFI_NO_BUTTONS = ("atp_button_nostock", "atp_button_nostock_perm", "atp_button_soon_available",
                   "atp_button_freeproduct", "atp_button_promotional")
HIFI_SHOP_ONLY = ("atp_message_offline_sale", "atp_message_limited_stock_shops")


def hifi_parse(page_html, site):
    """hifi.lu (Next.js + SAP Commerce): Bestand steht im Seitenquelltext als ATP-Block
    {addToCartMessage: atp_button_*, stockMessage: atp_message_*, canBeSold} direkt beim Produktcode.
    Rückgabe (in_stock, price, reason) – in_stock None, wenn der Block fehlt (Seitenumbau)."""
    t = page_html.replace('\\"', '"').replace('\\u0026', '&')
    m = re.search(r"/p/([A-Za-z0-9]+)", site["url"])
    code = str(site.get("code") or (m.group(1) if m else ""))
    price = None
    pm = re.search(r'"offers":\{[^{}]*?"price":([\d.]+)', t) or re.search(r'"value":([\d.]+)\}', t)
    if pm:
        price = f"{float(pm.group(1)):.2f}"
    atp = None
    # 1) Echtzeit-Info (initialRealtimeInfo): "atp":{...} gefolgt vom Produktcode
    for am in re.finditer(r'"atp":(\{[^{}]*\})', t):
        nxt = t[am.end():am.end() + 700]
        prev = t[max(0, am.start() - 700):am.start()]
        if f'"code":"{code}"' in nxt or f'"code":"{code}"' in prev:
            atp = am.group(1)
            break
    if atp is None:
        txt = visible_text(page_html)
        if "derzeit nicht verfügbar" in txt or "nicht mehr erhältlich" in txt:
            return False, price, "hifi: Text 'nicht verfügbar' (ATP-Block fehlt)"
        return None, price, "hifi: ATP-Block nicht gefunden"
    btn = (re.search(r'"addToCartMessage":"(?:atp\.)?([^"]+)"', atp) or [None, ""])[1]
    msg = (re.search(r'"stockMessage":"(?:atp\.)?([^"]+)"', atp) or [None, ""])[1]
    sold = '"canBeSold":false' not in atp
    in_stock = bool(btn) and sold and btn not in HIFI_NO_BUTTONS and msg not in HIFI_SHOP_ONLY
    # Echter Lagerstatus am Produkt: "states":["inStock"] / ["outOfStock"] / ["tempNoStock",...].
    # Zuordnung: das Lager-states-Array, das am nächsten HINTER einem "code":"<code>" steht (eingeloggt liegen
    # mehr Daten dazwischen, deshalb kein festes Fenster).
    states = None
    cand = [m_ for m_ in re.finditer(r'"states":(\[[^\]]*\])', t) if re.search(r"[Ss]tock|[Oo]rder", m_.group(1))]
    codes_at = [m_.end() for m_ in re.finditer(re.escape(f'"code":"{code}"'), t)]
    best = None
    for m_ in cand:
        before = [c for c in codes_at if c < m_.start()]
        if before:
            d = m_.start() - before[-1]
            if best is None or d < best[0]:
                best = (d, m_)
    if best is None and len(cand) == 1:
        best = (0, cand[0])
    if best is not None:
        states = re.findall(r'"(\w+)"', best[1].group(1))
    reason = f"hifi-atp: button={btn or '–'} stock={msg or '–'} canBeSold={sold}"
    if states is not None:
        reason += f" states={','.join(states)}"
        low = {x.lower() for x in states}
        if low & {"outofstock", "tempnostock", "nostock", "nostocktemp", "nostockperm"}:
            in_stock = False
        elif low & {"instock", "lowstock", "limitedstock", "preorder", "onorder"}:
            in_stock = in_stock or bool(sold)
    else:
        # ohne states: nur eindeutige Lager-Texte zählen – 'Vorbestellung' allein ist KEIN Bestand
        reason += " states=nicht gefunden"
        clear = msg.startswith("atp_message_stock") or msg in ("atp_message_in_stock", "atp_message_limited_stock",
                                                                 "atp_message_express", "atp_message_7days",
                                                                 "atp_message_pickup", "atp_message_click_collect")
        in_stock = in_stock and clear
        try:   # Seite einmal ablegen, um den Aufbau zu prüfen
            dbg = BASE / "cart-debug"
            dbg.mkdir(exist_ok=True)
            f = dbg / f"hifi-nostates-{code}.html"
            if not f.exists():
                f.write_text(page_html, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    if msg in HIFI_SHOP_ONLY:
        reason += " (nur im Laden)"
    return in_stock, price, reason


ME_BUYABLE = ("InStock", "PreOrder", "LimitedAvailability", "OnlineOnly", "BackOrder")


def mediaexpert_parse(page_html, site):
    """mediaexpert.pl: Die Produktseite kommt fertig vom Server.
    Lieferbar → JSON-LD "availability": InStock + Kaufbereich 'offer-available' mit Button 'DO KOSZYKA'.
    Nur im Laden → "availability": InStoreOnly ('ODBIERZ W SKLEPIE'). Nicht lieferbar → kein availability-Feld,
    Kaufbereich 'offer-unavailable' ('Produkt chwilowo niedostępny' + 'POWIADOM')."""
    av = (re.search(r'"availability"\s*:\s*"https?://schema\.org/(\w+)"', page_html) or [None, ""])[1]
    pm = re.search(r'"@type"\s*:\s*"Offer"[\s\S]{0,600}?"price"\s*:\s*"?([\d.]+)', page_html)
    price = f"{float(pm.group(1)):.2f}" if pm else None
    unavail = "offer-unavailable" in page_html
    cart = "add-to-cart-button" in page_html or "offer-available" in page_html
    if av in ME_BUYABLE or (cart and not unavail):
        return True, price, f"mediaexpert-html: availability={av or '–'} Warenkorb-Button={'ja' if cart else 'nein'}"
    if av == "InStoreOnly":
        return False, price, "mediaexpert-html: availability=InStoreOnly (nur im Laden)"
    if unavail or av:
        return False, price, f"mediaexpert-html: availability={av or '–'} offer-unavailable={'ja' if unavail else 'nein'}"
    return None, price, "mediaexpert-html: Kaufbereich nicht gefunden"


ECI_BUY = ("ADD", "PRESALE", "PRE_SALE", "PREORDER", "PRE_ORDER", "RESERVE", "BOOKING")
ECI_OUT = ("SOLD_OUT", "NOT_AVAILABLE", "UNAVAILABLE", "OUT_OF_STOCK", "COMING_SOON", "NOTIFY", "DISCONTINUED")


def eci_parse(page_html, site):
    """elcorteingles.es: Status steht im Quellcode als "_status" (Datenlayer) + JSON-LD availability.
    Lieferbar: _status ADD, InStock, Button 'Añadir a la cesta'. Ausverkauft: SOLD_OUT, SoldOut, Button 'AGOTADO'."""
    st = (re.search(r'"_status"\s*:\s*"([A-Z_]+)"', page_html) or [None, ""])[1]
    av = (re.search(r'"availability"\s*:\s*"https?://schema\.org/(\w+)"', page_html) or [None, ""])[1]
    btn = (re.search(r'aria-label="([^"]*)"\s+id="add_to_cart_main_button"', page_html) or [None, ""])[1]
    pm = re.search(r'"@type"\s*:\s*"Offer"[\s\S]{0,400}?"price"\s*:\s*"?([\d.]+)', page_html)
    price = f"{float(pm.group(1)):.2f}" if pm else None
    label = btn.split(" ", 1)[0].upper() if btn else "–"
    reason = f"eci-html: status={st or '–'} availability={av or '–'} button={label}"
    if st in ECI_BUY or (not st and av in ("InStock", "PreOrder", "LimitedAvailability")):
        return True, price, reason
    if st in ECI_OUT or av in ("SoldOut", "OutOfStock", "Discontinued") or btn.upper().startswith("AGOTADO"):
        return False, price, reason
    if st:   # unbekannter Status → nach JSON-LD entscheiden, im Log sichtbar
        return av in ("InStock", "PreOrder", "LimitedAvailability"), price, reason + " (unbekannter Status)"
    return None, price, "eci-html: Status nicht gefunden"


def check_site(site, state):
    key = site["url"]
    st = state.setdefault(key, {"in_stock": None, "fails": 0, "last_alert": 0, "last_ok": None})
    if site.get("api") == "bigbang":
        try:
            item = bigbang_lookup(site["code"])
            st["fails"] = 0
            st["last_ok"] = time.time()
            if item is None:
                in_stock, price, reason = False, None, "bigbang-api: nicht gelistet (Seite offline)"
            else:
                in_stock = bool(item.get("is_available")) and int(item.get("available_qty") or 0) > 0
                price = item.get("price_custom")
                reason = f"bigbang-api: avail={item.get('is_available')} qty={item.get('available_qty')} status={item.get('status')}"
                if item.get("shopping_cart_code"):
                    site["shopping_cart_code"] = item["shopping_cart_code"]
                try:   # Produkt-ID/Link für Quicktask in products.json aktuell halten
                    import autocart
                    autocart.remember_product(item, site["url"], site["name"])
                except Exception:  # noqa: BLE001
                    pass
            _apply_result(site, st, in_stock, price, reason)
            return
        except Exception as e:  # noqa: BLE001
            log(f"  {site['name']}: Big-Bang-API Fehler ({e}) – nehme HTML-Seite")
    try:
        code, page_html = fetch(site["url"], site)
    except Exception as e:  # noqa: BLE001
        code, page_html = None, ""
        log(f"  Fetch-Fehler {site['name']}: {e}")

    if code == 404 and site.get("may_404"):
        st["fails"] = 0
        _apply_result(site, st, False, None, "Seite noch offline (404)")
        return
    if code != 200 or len(page_html) < 500:
        st["fails"] += 1
        log(f"  {site['name']}: HTTP {code}, len={len(page_html)} (fails={st['fails']})")
        if st["fails"] in (15, 60, 240) and not site.get("quiet_fail"):  # nur bei echter Dauerblockade warnen
            discord(content=f"⚠️ {site['name']} liefert seit {st['fails']} Checks HTTP {code} – Bot-Schutz? {site['url']}")
        return
    st["fails"] = 0
    st["last_ok"] = time.time()

    if site.get("api") in ("hifi", "mediaexpert", "eci"):
        in_stock, price, reason = {"hifi": hifi_parse, "mediaexpert": mediaexpert_parse, "eci": eci_parse}[site["api"]](page_html, site)
        if in_stock is not None:
            _apply_result(site, st, in_stock, price, reason)
            return
        log(f"  {site['name']}: {reason} – nehme allgemeine Erkennung")

    text = visible_text(page_html)
    in_stock, price, reason = heuristic(page_html, text, site)

    use_llm = (LLM_MODE == "always") or (LLM_MODE == "fallback" and in_stock is None) \
        or site.get("llm_always", False)
    if site.get("llm") is False:
        use_llm = False
    if use_llm:
        import hashlib
        digest = hashlib.md5(text[:4000].encode("utf-8", "ignore")).hexdigest()
        since = time.time() - st.get("last_llm", 0)
        if digest == st.get("llm_hash") and since < 3600:
            use_llm = False  # Seite unverändert → letzte LLM-Antwort gilt weiter, kein neuer Aufruf
        elif since < LLM_MIN_GAP:
            use_llm = False
        if use_llm:
            st["last_llm"] = time.time()
            st["llm_hash"] = digest
    if use_llm:
        res = llm_check(site["url"], text)
        if res:
            l_in, l_price, conf, l_reason = res
            st["llm_result"] = [l_in, l_price, conf, l_reason]
            if in_stock is None or conf >= 0.8:
                in_stock, price, reason = l_in, (l_price or price), f"llm({conf:.2f}): {l_reason} | {reason}"
    elif in_stock is None and site.get("llm") is not False and st.get("llm_result") and st.get("llm_hash"):
        l_in, l_price, conf, l_reason = st["llm_result"]
        in_stock, price, reason = l_in, (l_price or price), f"llm-cached({conf:.2f}): {l_reason}"
    if in_stock is None:
        log(f"  {site['name']}: unklar ({reason}) – keine Meldung")
        return

    _apply_result(site, st, in_stock, price, reason)

DISCOVERED_FILE = BASE / "discovered.json"
DISCOVER_DEBUG = "--discover" in sys.argv
CONSOLE_WORDS = re.compile(r"playstation[\s_-]*5|ps[\s_-]*5", re.I)
# immer Zubehör (auch wenn "PS5" im Namen steht)
ACCESSORY_HARD = re.compile(
    r"(kryt|cover|plates?\b|funda|obal|skin|polep|stojan|soporte|vertical-stand|nab[ií]ja|charging|cargador|"
    r"headset|sl[uú]chadl|auricular|kamera|camera|c[aá]mara|pulse|portal|vr2|vr-2|volante|wheel|kabel|cable|"
    r"tarjeta|predplat|subscription|ps-plus|reacondicionad|seminuev|segunda-mano|rozbalen|bazar|pouzit|"
    r"unidad-de-disco|unidad de disco|disc-drive-only)", re.I)
# Zubehör nur, wenn kein Konsolen-Wort dabei ist (Bundles "PS5 + 2 DualSense" / "+ Spiel" sollen bleiben)
ACCESSORY_SOFT = re.compile(r"(ovl[aá]da[cč]|controller|mando|gamepad|dualsense|hra|game\b|juego|videojuego)", re.I)
CONSOLE_STRONG = re.compile(r"(konzol|console|consola|slim|\bpro\b|-pro-|-pro$|digital|edition|edici[oó]n|"
                            r"1-?tb|825|chassis|chasis|e-chassis)", re.I)


def _slug_name(url):
    parts = [p for p in url.split("?")[0].rstrip("/").split("/")[3:] if p and not p.isdigit()]
    slug = max(parts, key=len) if parts else url.rstrip("/").split("/")[-1]
    slug = re.sub(r"\.(htm|html|php)$", "", slug)
    slug = re.sub(r"[-_]+", " ", slug)
    return slug[:70]


def _same_shop(a, b):
    da = a.split("/")[2].replace("www.", "")
    db = b.split("/")[2].replace("www.", "")
    return da == db


def discover_links(listing):
    """Holt eine Such-/Kategorieseite und gibt Konsolen-Produktlinks zurück: [(url, name)]."""
    code, page_html = fetch(listing["url"], listing)
    if code != 200 or len(page_html) < 2000:
        log(f"  Listing {listing['name']}: HTTP {code}, len={len(page_html)}")
        return None
    from urllib.parse import urljoin
    inc = re.compile(listing["include"], re.I) if listing.get("include") else None
    exc = re.compile(listing["exclude"], re.I) if listing.get("exclude") else None
    found = {}
    banned = set()
    for m in re.finditer(r'<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', page_html, re.S | re.I):
        href, inner = m.group(1), m.group(2)
        url = urljoin(listing["url"], htmllib.unescape(href)).split("#")[0]
        if not url.startswith("http") or not _same_shop(url, listing["url"]):
            continue
        if listing.get("strip_query", True):
            url = url.split("?")[0]
        if url.rstrip("/") == listing["url"].split("?")[0].rstrip("/"):
            continue
        label = re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", inner))).strip()
        blob = f"{url} {label}"
        if inc and not inc.search(blob):
            continue
        if not CONSOLE_WORDS.search(blob.replace("-", " ")):
            continue
        path = "/".join(url.split("/")[3:]).lower()
        slug = path + " " + label.lower()
        if url in banned:
            continue
        if ACCESSORY_HARD.search(slug) or (exc and exc.search(blob)) or \
                (ACCESSORY_SOFT.search(slug) and not CONSOLE_STRONG.search(slug)):
            banned.add(url)
            found.pop(url, None)
            continue
        if url not in found or (label and len(label) > len(found[url])):
            found[url] = label
    if DISCOVER_DEBUG:
        n_links = len(re.findall(r"<a\b", page_html, re.I))
        n_ps = len(re.findall(r'href=["\'][^"\']*(playstation|ps5|ps-5)', page_html, re.I))
        print(f"   [Diagnose] HTTP {code}, {len(page_html)} Zeichen, {n_links} Links gesamt, "
              f"{n_ps} Links mit 'playstation/ps5', {len(banned)} als Zubehör aussortiert")
    return [(u, (n if 8 < len(n) < 120 else _slug_name(u))) for u, n in found.items()]


def main():
    global BACKEND
    once = "--once" in sys.argv
    discover_only = "--discover" in sys.argv
    backend_on = "--backend" in sys.argv
    if backend_on:
        os.environ["BB_HEADLESS"] = "0" if "--show" in sys.argv else "1"
        if "--workers" in sys.argv:
            os.environ["BB_WORKERS"] = sys.argv[sys.argv.index("--workers") + 1]
        if "--api-port" in sys.argv:
            os.environ["BB_API_PORT"] = sys.argv[sys.argv.index("--api-port") + 1]
    if "--tasks" in sys.argv:   # priv.huncho: Tasks aus CSV statt sites.json
        import tasks as _tasks
        tfile = sys.argv[sys.argv.index("--tasks") + 1]
        raw, terr = _tasks.load(tfile)
        for e in terr:
            log(f"  ⚠️ Task-Datei: {e}")
        for s_ in raw:
            if not s_.get("code") and s_.get("bb_id"):
                try:
                    it = bigbang_lookup_id(s_["bb_id"])
                    if it:
                        s_["code"] = str(it["code"])
                        s_["url"] = "https://www.bigbang.si" + it.get("url_without_domain", "/")
                        log(f"  Task {s_['name']}: Produkt-ID {s_['bb_id']} → Artikelnummer {s_['code']}")
                    else:
                        log(f"  ⚠️ Task {s_['name']}: Produkt-ID {s_['bb_id']} nicht gefunden – Task übersprungen")
                except Exception as e:  # noqa: BLE001
                    log(f"  ⚠️ Task {s_['name']}: ID-Abfrage fehlgeschlagen ({e})")
        raw = [s_ for s_ in raw if s_.get("code")]
        acc = _tasks.account(raw)
        if acc:   # Login aus der Task-Datei hat Vorrang vor .env
            os.environ["BB_EMAIL"], os.environ["BB_PASSWORD"] = acc["email"], acc["password"]
            log(f"  🔑 Login aus Task-Datei: {acc['email']}")
        log(f"  📄 Task-Datei {Path(tfile).name}: {len(raw)} Tasks – " +
            ", ".join(f"{s_['name']} [{ {'0': 'AUS', 'dry': 'DRY', '1': 'AN'}[s_['mode']] }]" for s_ in raw))
    elif len(SITES_FILES) > 1:
        raw = [x for f in SITES_FILES for x in load_json(f, [])]
    else:
        raw = load_json(SITES_FILE, [])
    listings = [s for s in raw if s.get("type") == "listing" and s.get("enabled", True)]
    products = [s for s in raw if s.get("type") != "listing" and s.get("enabled", True)]
    known_urls = {s["url"] for s in raw if s.get("type") != "listing"}  # auch deaktivierte nicht neu anlegen
    discovered = load_json(DISCOVERED_FILE, {})
    lock = threading.Lock()

    def add_discovered(listing, items, notify):
        added = []
        defaults = listing.get("product_defaults", {})
        for url, name in items:
            if url in known_urls:
                continue
            known_urls.add(url)
            site = {"name": f"{name} – {listing.get('shop_short', listing['name'])}",
                    "shop": listing.get("shop", url.split("/")[2]), "url": url, "enabled": True,
                    "discovered_from": listing["url"], **defaults}
            with lock:
                products.append(site)
            discovered.setdefault(listing["url"], {})[url] = name
            added.append(site)
        if added:
            save_json(DISCOVERED_FILE, discovered)
            log(f"  Listing {listing['name']}: {len(added)} neue Produkte – " + ", ".join(s["name"] for s in added))
            if notify:
                for s in added:
                    discord(embed={"title": f"🆕 Neues Produkt im Listing: {s['name']}", "url": s["url"],
                                   "color": 0x3498DB, "description": f"Gefunden auf {listing['name']} – wird ab jetzt überwacht."})
        return added

    # bereits bekannte Funde wieder aufnehmen
    for listing in listings:
        prev = discovered.get(listing["url"], {})
        add_discovered(listing, list(prev.items()), notify=False)
        for url in list(prev):
            known_urls.add(url)

    if discover_only:
        for listing in listings:
            items = discover_links(listing)
            print(f"\n=== {listing['name']} ({listing['url']}) → {'FEHLER' if items is None else len(items)}")
            for u, n in (items or []):
                print(f"   {n}\n      {u}")
        for c in _contexts.values():
            c.close()
        return

    if "--cart-login" in sys.argv:
        import autocart
        autocart.login_flow()
        return
    if "--bb-check" in sys.argv:
        for s in products:
            if s.get("api") == "bigbang":
                t0 = time.time()
                try:
                    it = bigbang_lookup(s["code"])
                    print(f"{s['name']}: {'NICHT GELISTET (Seite offline)' if it is None else it}  [{(time.time()-t0)*1000:.0f} ms]")
                except Exception as e:  # noqa: BLE001
                    print(f"{s['name']}: FEHLER {e}")
        return
    if "--cart-test" in sys.argv:
        import autocart
        autocart.SHOPS = {("bigbang" if "bigbang.si" in s["url"] else "mimovrste") for s in products if s.get("auto_cart")} or autocart.SHOPS
        autocart.test_flow(sys.argv[sys.argv.index("--cart-test") + 1], real_discord=discord)
        return
    if "--hook-test" in sys.argv:   # Beispiel-Webhooks an Discord schicken (ohne @everyone)
        import autocart as ac
        discord(content="🧪 Webhook-Test", embed=ac.hook("Checkout Ready 🛒", ac.BLUE, "PS5 Digital E-Chassis 825GB (TEST)", fields=[
            ("Mode", "Manuell", True), ("Payment", "Po predračunu (TRR) ✓", True), ("Shipping", "Pošta", True),
            ("Speed", "2.8s", True), ("Next", "Im Cart-Fenster am Mac 'Oddaj naročilo' klicken", False)]))
        discord(embed=ac.hook("Successful Checkout! 🎉", ac.GREEN, "PS5 Digital E-Chassis 825GB (TEST)", fields=[
            ("Total", "603.99 €", True), ("Payment", "Po predračunu (TRR)", True), ("Order", "||0000000||", True),
            ("Mode", "Auto", True), ("Info", "Zahlungsdaten kommen per Mail – Frist 8 Tage", False)]))
        discord(embed=ac.hook("Checkout Failed", ac.RED_C, "PS5 Digital E-Chassis 825GB (TEST)", fields=[
            ("Grund", "Big Bang lehnt ab: error_out_of_stock", False), ("Next", "Schnell manuell carten", False)]))
        print("3 Test-Webhooks gesendet")
        return
    if "--cart-check" in sys.argv:
        import autocart
        autocart.check_flow()
        return
    if any(s.get("auto_cart") for s in products):
        import autocart
        autocart.SHOPS = {("bigbang" if "bigbang.si" in s["url"] else "mimovrste") for s in products if s.get("auto_cart")}
        if "--tasks" in sys.argv:
            bb_tasks = [s_ for s_ in products if s_.get("api") == "bigbang"]
            autocart.TASK_TABS = [(s_["name"], s_["url"]) for s_ in bb_tasks]
            autocart.TASK_SITES = {str(s_["code"]): s_ for s_ in bb_tasks}
            autocart.DEFAULT_SITE = bb_tasks[0] if bb_tasks else {}
            autocart.TASK_FILE = sys.argv[sys.argv.index("--tasks") + 1]
            autocart.BB_EMAIL = os.getenv("BB_EMAIL", autocart.BB_EMAIL)
            autocart.BB_PASSWORD = os.getenv("BB_PASSWORD", autocart.BB_PASSWORD)
            autocart.PROFILE = autocart._profile_dir(autocart.BB_EMAIL)   # eigenes Browser-Profil pro Account
            log(f"  🗂️ Browser-Profil: {autocart.PROFILE.name}")
        if "bigbang" in autocart.SHOPS:
            import menu
            menu.startup_menu(autocart, [s for s in products if s.get("api") == "bigbang" and s.get("code")])
        autocart.start(log, discord, headless=os.getenv("CART_HEADLESS", "0") == "1")
        autocart.wait_until_logged_in()   # Enter im Terminal, sobald du im Cart-Fenster eingeloggt bist
    state = load_json(STATE_FILE, {})
    # Auto-Cart-Produkte: Bestand vom letzten Lauf vergessen → ist beim Start schon etwas auf Lager, wird sofort gecartet
    for s_ in products:
        if s_.get("auto_cart") or str(s_.get("checkout", "0")) in ("dry", "1"):   # Bot-Tasks: beim Start neu bewerten
            for k in (s_["url"], s_.get("code")):
                if k in state:
                    state[k]["in_stock"] = None
    log(f"Start: {len(products)} Seiten + {len(listings)} Listings, Intervall {INTERVAL}s±{JITTER}, "
        f"LLM={LLM_MODE} ({OPENROUTER_MODEL}), HTTP={'curl_cffi' if IMPERSONATE else 'requests'}")
    if "--notify-start" in sys.argv:
        extra = ""
        if "autocart" in sys.modules:
            ac = sys.modules["autocart"]
            if "bigbang" in ac.SHOPS:
                extra = (" | Auto-Bestellen: " + {"0": "AUS", "dry": "DRY (Test)", "1": "AN"}.get(ac.BB_AUTO_SUBMIT, ac.BB_AUTO_SUBMIT)
                         + (f" für {', '.join(sorted(ac.BB_AUTO_SUBMIT_PRODUCTS))}" if ac.BB_AUTO_SUBMIT != "0" else ""))
        discord(content=f"🟢 {os.getenv('BOT_NAME', 'PS5 Monitor')} gestartet – {len(products)} Seiten + {len(listings)} Listings, alle {INTERVAL}s{extra}")

    from concurrent.futures import ThreadPoolExecutor
    browser_q = []  # Listings, die den Browser brauchen, laufen im Browser-Thread mit

    def run_listing(listing, first):
        st = state.setdefault("listing:" + listing["url"], {"last": 0})
        if not first and time.time() - st["last"] < listing.get("every_min", 10) * 60:
            return
        st["last"] = time.time()
        try:
            items = discover_links(listing)
        except Exception as e:  # noqa: BLE001
            log(f"  Listing-Fehler {listing['name']}: {e}")
            return
        if items is not None:
            add_discovered(listing, items, notify=not first and listing.get("notify_new", True))

    # Browser-Thread: Browser-Produkte + Browser-Listings, alles in EINEM Thread (Playwright-Regel)
    def _browser_loop():
        first = True
        if BACKEND is None and any(s.get("api") == "hifi" and str(s.get("checkout", "0")) in ("dry", "1") for s in products) \
                and os.getenv("SHOP_WARMUP", "1") != "0":
            try:
                import shopcheckout
                shopcheckout.startup(products, lambda: _get_browser(_headless_default()), log, _bg_notify)
            except Exception as e:  # noqa: BLE001
                log(f"  🔥 Warm-up-Fehler: {e}")
        while True:
            t0 = time.time()
            for listing in [l for l in listings if l.get("fetch") == "browser"]:
                run_listing(listing, first)
            with lock:
                bsites = [s for s in products if s.get("fetch") == "browser"]
            bsites.sort(key=lambda s: str(s.get("checkout", "0")) not in ("dry", "1"))   # Bot-Tasks zuerst prüfen
            for site in bsites:
                if _due(site, state):
                    _safe_check(site, state)
            first = False
            if bsites:
                log(f"Browser-Runde fertig in {time.time() - t0:.0f}s")
            if once:
                return
            iv = _live_interval()
            time.sleep(max(5, iv + random.uniform(-min(JITTER, iv // 4), min(JITTER, iv // 4))))

    bt = None
    if any(s.get("fetch") == "browser" for s in products + listings):
        bt = threading.Thread(target=_browser_loop, daemon=True, name="browser")
        bt.start()

    if backend_on:   # Checkouts headless im Worker-Pool, Monitor bleibt frei für die Überwachung
        import backend as _backend
        BACKEND = _backend.Pool(workers=_backend.WORKERS, headless=_backend.HEADLESS, log=log, notify=_bg_notify).start()
        if "--no-api" not in sys.argv:
            _backend.serve_api(BACKEND, _backend.API_PORT)
        armed = [s for s in products if s.get("api") == "hifi" and str(s.get("checkout", "0")) in ("dry", "1")]
        if armed and os.getenv("SHOP_WARMUP", "1") != "0":
            log(f"  🔥 Warm-up für {len(armed)} Account(s) im Hintergrund")
            BACKEND.warmup(armed)

    domain_threads = {}

    def _domain_loop(domain):
        while True:
            t0 = time.time()
            with lock:
                dsites = [s for s in products if s.get("fetch") != "browser" and s["url"].split("/")[2] == domain]
            if dsites:
                _domain_round(domain, dsites, state)
                if len(dsites) > 3:
                    log(f"Runde {domain} fertig in {time.time() - t0:.0f}s ({len(dsites)} Seiten)")
            if once:
                return
            iv = min([s.get("interval", INTERVAL) for s in dsites] or [INTERVAL])
            jit = min(JITTER, max(1, iv // 4))
            time.sleep(max(3, iv + random.uniform(-jit, jit)))

    def _quick_watcher():
        """Überwacht quick.txt (./quick.sh LINK) und – falls konfiguriert – Discord ('!cart LINK')."""
        qfile = BASE / "quick.txt"
        bot_token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
        channel = os.getenv("DISCORD_CHANNEL_ID", "").strip()
        last_id = None
        if bot_token and channel:
            log("  ⚡ Discord aktiv:  !cart <link|artikelnr|id>  = carten   |   !checkout <link|artikelnr|id>  = carten + bestellen (nur bei AN)")
        while True:
            try:
                if qfile.exists():
                    lines = [l.strip() for l in qfile.read_text(encoding="utf-8").splitlines() if l.strip()]
                    qfile.unlink()
                    for l in lines:
                        import autocart
                        if l.lower().startswith("mode "):   # vom Dashboard: Auto-Bestellen umschalten
                            v = {"aus": "0", "off": "0", "0": "0", "dry": "dry", "test": "dry", "an": "1", "on": "1", "1": "1"}.get(l.split()[1].lower())
                            if v:
                                autocart.BB_AUTO_SUBMIT = v
                                log(f"  ⚙️ Auto-Bestellen jetzt: {dict(zip(['0', 'dry', '1'], ['AUS', 'DRY', 'AN']))[v]}")
                            continue
                        if l.lower().startswith("products"):
                            autocart.BB_AUTO_SUBMIT_PRODUCTS = {c.strip() for c in l[8:].replace(" ", ",").split(",") if c.strip()}
                            log(f"  ⚙️ Auto-Bestellen für: {', '.join(sorted(autocart.BB_AUTO_SUBMIT_PRODUCTS)) or 'keine Produkte'}")
                            continue
                        co = l.lower().startswith("checkout ")
                        arg = l[9:] if co else l
                        ok, msg = autocart.quicktask(arg, log, checkout=co)
                        if ok is not None:
                            discord(content=f"{'🧾 Checkout' if co else '⚡ Quicktask'} {'gestartet' if ok else 'abgelehnt'}: {arg.strip()} ({msg})")
                if bot_token and channel:
                    r = http.get(f"https://discord.com/api/v10/channels/{channel}/messages?limit=5",
                                 headers={"Authorization": f"Bot {bot_token}"}, timeout=10)
                    if r.status_code == 200:
                        msgs = r.json()
                        if last_id is None:
                            last_id = msgs[0]["id"] if msgs else "0"
                        for msg in sorted(msgs, key=lambda x: int(x["id"])):
                            if int(msg["id"]) <= int(last_id):
                                continue
                            last_id = msg["id"]
                            content = (msg.get("content") or "").strip()
                            allowed = [u.strip().lower() for u in os.getenv("DISCORD_ALLOWED_USERS", "").split(",") if u.strip()]
                            author = (msg.get("author") or {}).get("username", "").lower()
                            low = content.lower()
                            cmd = "!checkout" if low.startswith("!checkout ") else ("!cart" if low.startswith("!cart ") else None)
                            if cmd and allowed and author not in allowed:
                                discord(content=f"⛔ {cmd} von {author} ignoriert (nicht in DISCORD_ALLOWED_USERS)")
                                continue
                            if cmd:
                                import autocart
                                arg = content[len(cmd) + 1:]
                                ok, res = autocart.quicktask(arg, log, checkout=(cmd == "!checkout"))
                                if ok is not None:
                                    label = "🧾 Checkout" if cmd == "!checkout" else "⚡ Quicktask"
                                    discord(content=f"{label} {'gestartet' if ok else 'abgelehnt'} von {msg['author']['username']}: {arg.strip()} ({res})")
                    elif r.status_code in (401, 403):
                        log(f"  Discord-Quicktask: kein Zugriff (HTTP {r.status_code}) – Token/Channel/Rechte prüfen")
                        bot_token = ""
            except Exception as e:  # noqa: BLE001
                log(f"  Quicktask-Fehler: {e}")
            time.sleep(1.5)

    if any(s.get("auto_cart") for s in products):
        threading.Thread(target=_quick_watcher, daemon=True, name="quick").start()

    first = True
    last_save = 0
    try:
        while True:
            for listing in [l for l in listings if l.get("fetch") != "browser"]:
                run_listing(listing, first)
            first = False
            with lock:
                domains = {s["url"].split("/")[2] for s in products if s.get("fetch") != "browser"}
            for d in domains:
                if d not in domain_threads:
                    t = threading.Thread(target=_domain_loop, args=(d,), daemon=True, name=d)
                    domain_threads[d] = t
                    t.start()
            if once:
                for t in domain_threads.values():
                    t.join(timeout=600)
                if bt:
                    bt.join(timeout=300)
                if BACKEND is not None:   # eingereihte Checkouts noch abarbeiten
                    while any(t.status in ("queued", "running") for t in BACKEND.tasks.values()):
                        time.sleep(1)
                    BACKEND.stop()
                save_json(STATE_FILE, state)
                break
            if time.time() - last_save > 30:
                save_json(STATE_FILE, state)
                last_save = time.time()
            time.sleep(5)
    except KeyboardInterrupt:
        save_json(STATE_FILE, state)
        log("Beendet (Ctrl+C)")
        os._exit(0)


_domain_state = {}


_last_iv = [None]


def _live_interval():
    """Delay zwischen Browser-Runden. Bei --sites live änderbar über .delay-<name> (priv.huncho schreibt die Datei)."""
    iv = INTERVAL
    if PROFILE_SUFFIX:
        try:
            iv = max(5, int(float((BASE / f".delay{PROFILE_SUFFIX}").read_text().strip())))
        except Exception:  # noqa: BLE001
            pass
    if _last_iv[0] is not None and iv != _last_iv[0]:
        log(f"  ⏱️ Monitor-Delay jetzt {iv}s")
    _last_iv[0] = iv
    return iv


def _due(site, state):
    """Seiten mit eigenem Intervall (every_sec) nur prüfen, wenn fällig."""
    every = site.get("every_sec")
    if not every:
        return True
    st = state.setdefault(site["url"], {"in_stock": None, "fails": 0, "last_alert": 0, "last_ok": None})
    if time.time() - st.get("last_check", 0) < every:
        return False
    st["last_check"] = time.time()
    return True


def _domain_round(domain, sites_, state):
    ds = _domain_state.setdefault(domain, {"until": 0, "strikes": 0})
    if time.time() < ds["until"]:
        return  # Shop pausiert nach Blockade (Backoff)
    blocked = 0
    for i, site in enumerate(sites_):
        if not _due(site, state):
            continue
        if i:
            time.sleep(random.uniform(1.5, 3.5))  # Abstand zwischen Seiten desselben Shops
        _safe_check(site, state)
        st = state.get(site["url"], {})
        if st.get("fails", 0) > 0:
            blocked += 1
    if blocked and blocked >= max(2, len(sites_) // 2):
        ds["strikes"] += 1
        pause = min(300, 30 * 2 ** (ds["strikes"] - 1))
        ds["until"] = time.time() + pause
        log(f"  ⏸ {domain}: {blocked}/{len(sites_)} blockiert → {pause}s Pause")
    elif not blocked:
        ds["strikes"] = 0


def _safe_check(site, state):
    try:
        check_site(site, state)
    except Exception as e:  # noqa: BLE001
        log(f"  Fehler bei {site['name']}: {e}")


if __name__ == "__main__":
    main()
