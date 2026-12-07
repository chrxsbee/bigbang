"""
Auto-Cart für mimovrste: legt eine Konsole sofort nach dem Restock in den Warenkorb deines Accounts.
Läuft in einem eigenen Thread mit eigenem Browser-Profil (./cart-profile), in dem du einmal eingeloggt bist.
Danach hast du ~20 Minuten Zeit, am Handy oder Mac auszuchecken. Bezahlt wird NICHT automatisch.
"""
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path

BASE = Path(__file__).parent
def _profile_dir(email=""):
    """Eigenes Browser-Profil pro Account – so können mehrere Instanzen (verschiedene Logins) parallel laufen,
    ohne sich die Sitzung zu teilen. Ohne E-Mail bleibt das klassische ./cart-profile."""
    email = (email or "").strip().lower()
    if not email:
        return BASE / "cart-profile"
    slug = re.sub(r"[^a-z0-9]+", "_", email.split("@")[0]).strip("_") or "konto"
    return BASE / "profiles" / f"cart-profile-{slug}"


PROFILE = _profile_dir(os.getenv("BB_EMAIL", ""))
CART_URL = "https://www.mimovrste.com/kosarica"
BUTTON = '[data-testid="add-to-cart-button"]'

_q = queue.Queue()
_started = False
SHOPS = {"mimovrste", "bigbang"}   # wird von monitor.py anhand der sites.json gesetzt
_status_ready = threading.Event()   # Worker hat Login-Status geprüft
_login_done = threading.Event()     # Du hast im Terminal Enter gedrückt
_status = {}
_log_ref = [print]
_bb_carted = []   # in diesem Lauf gecartete shopping_cart_codes (für den Versand aller Pakete)
TASK_TABS = []   # [(task_name, url)] – monitor.py setzt das im Task-Modus: ein Tab pro Task im Cart-Fenster   # Log-Funktion für Auto-Login (wird beim Start gesetzt)

# Big Bang Zahlungsart (Bestellübersicht, Radio input[name="payment"]):
#   2 = "Po predračunu (nakazilo na TRR)"  (code opca_uplatnica)   3 = Karte (bankart)
# Per .env änderbar: BB_PAYMENT_ID=3 → Karte, BB_PAYMENT_ID= (leer) → Zahlungsart nicht anfassen.
BB_PAYMENT_ID = os.getenv("BB_PAYMENT_ID", "2").strip()
PAY_NAMES = {"2": "Po predračunu (TRR)", "3": "Karte"}
BB_PAYMENT_NAME = PAY_NAMES.get(BB_PAYMENT_ID, f"Zahlungsart {BB_PAYMENT_ID}")
# Auto-Login (Big-Bang-Konto) – Zugangsdaten nur lokal in .env
BB_EMAIL = os.getenv("BB_EMAIL", "").strip()
BB_PASSWORD = os.getenv("BB_PASSWORD", "")
BB_AUTO_LOGIN = os.getenv("BB_AUTO_LOGIN", "1").strip() != "0"
# Warenkorb beim Start leeren (Reste von Tests/alten Läufen würden die Sicherheitsprüfung blockieren)
BB_CLEAR_CART = os.getenv("BB_CLEAR_CART", "1").strip() != "0"
# Warm-up-Run beim Start: günstiges Produkt einmal komplett bis zur Bestellübersicht durchspielen, dann wieder raus
BB_WARMUP = os.getenv("BB_WARMUP", "1").strip() != "0"
BB_WARMUP_PRODUCT = os.getenv("BB_WARMUP_PRODUCT", "5000117126").strip()   # JBL Tune 520BT (44,99 €, gut lieferbar)
# Quick Checkout (C / !checkout): so lange versuchen, bis das Produkt kaufbar ist (Sekunden)
BB_QUICK_RETRY_S = float(os.getenv("BB_QUICK_RETRY_S", "600") or 600)
# Bestellung direkt über die Schnittstelle abschicken (wie der Button, aber ohne die Übersicht zu laden)
BB_API_SUBMIT = os.getenv("BB_API_SUBMIT", "1").strip() != "0"
# Precart: Produkt liegt (ausverkauft) im Warenkorb → Warenkorb überwachen, sobald kaufbar sofort auschecken
BB_PRECART_POLL = float(os.getenv("BB_PRECART_POLL", "1.5") or 1.5)
PRECART = {}          # code → {"site": Task, "status": waiting|triggered|done, "scc": …, "last_add": t}
_precart_last = [0.0]

BB_PRECART_POLL_JS = """async () => {
    const j = await (await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'})).json().catch(() => null);
    if (!j || !j.data) return null;
    const d = j.data, c = d.cart || {};
    return {ready: !!c.is_order_ready, total: Number((d.total || {}).total),
            items: (d.parcels || []).flatMap(p => p.items || []).map(i => ({code: String(i.code), scc: i.shopping_cart_code,
                qty: Number(i.quantity), avail: Number(i.available_quantity || 0),
                errors: (i.errors || []).map(e => ({label: e.label_name, qty: e.qty}))}))};
}"""

BB_PRECART_ADD_JS = """async ([code, qty]) => {
    const P = async (u, b, m) => { const r = await fetch(u, {method: m || 'POST', credentials: 'include',
        headers: {'content-type': 'application/json'}, body: JSON.stringify(b)}); return r.json().catch(() => ({})); };
    const p = await P('/api/nuxtapi/catalog/products/', {code: [String(code)], only_available: false, limit: 5,
        response_fields: ['code', 'shopping_cart_code', 'title']});
    const hit = (((p || {}).data || {}).items || []).find(i => String(i.code) === String(code));
    if (!hit) return {ok: false, why: 'Produkt nicht gelistet'};
    const c = await (await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'})).json().catch(() => ({}));
    const old = (((c.data || {}).parcels) || []).flatMap(x => x.items || []).find(i => String(i.code) === String(code));
    if (old) await P('/hapi/latest/webshop/product/', [{shopping_cart_code: old.shopping_cart_code}], 'DELETE');
    const a = await P('/hapi/latest/webshop/product/', [{shopping_cart_code: hit.shopping_cart_code, quantity: Number(qty) || 1, services: []}]);
    return {ok: !!(a && a.success), why: ((a || {}).data || {}).label_name, scc: hit.shopping_cart_code, title: hit.title};
}"""

BB_REMOVE_OTHERS_JS = """async (code) => {
    const c = await (await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'})).json().catch(() => ({}));
    const others = (((c.data || {}).parcels) || []).flatMap(x => x.items || []).filter(i => String(i.code) !== String(code));
    if (others.length)
        await fetch('/hapi/latest/webshop/product/', {method: 'DELETE', credentials: 'include', headers: {'content-type': 'application/json'},
            body: JSON.stringify(others.map(i => ({shopping_cart_code: i.shopping_cart_code})))});
    return others.map(i => ({code: String(i.code), qty: Number(i.quantity)}));
}"""   # getestet: Bestellung 6828825 korrekt mit Po predračunu

BB_CLEAR_JS = """async () => {
    const c = await (await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'})).json().catch(() => ({}));
    const codes = [];
    for (const p of ((c.data || {}).parcels || [])) for (const it of (p.items || []))
        if (it.shopping_cart_code) codes.push({shopping_cart_code: it.shopping_cart_code});
    if (!codes.length) return {removed: 0, ok: true};
    const r = await fetch('/hapi/latest/webshop/product/', {method: 'DELETE', credentials: 'include',
        headers: {'content-type': 'application/json'}, body: JSON.stringify(codes)});
    const after = await (await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'})).json().catch(() => ({}));
    const left = ((after.data || {}).parcels || []).reduce((n, p) => n + (p.items || []).length, 0);
    return {removed: codes.length, left, ok: r.ok && left === 0};
}"""
_last_autologin = [0.0]

# Automatisch 'Oddaj naročilo' klicken (verbindliche Bestellung!):
#   BB_AUTO_SUBMIT=0   (Standard) aus – du klickst selbst
#   BB_AUTO_SUBMIT=dry alle Prüfungen laufen, Klick wird nur geloggt (zum Testen, bestellt nichts)
#   BB_AUTO_SUBMIT=1   klickt – für die Produkte in BB_AUTO_SUBMIT_PRODUCTS und bei Discord "!checkout"
# Beim Start (./run.sh) kannst du das auch per Pfeiltasten-Menü für die Session umstellen.
BB_AUTO_SUBMIT = os.getenv("BB_AUTO_SUBMIT", "0").strip().lower()
# Big-Bang-Artikelnummern (code), für die bei AN automatisch bestellt wird – kommagetrennt
BB_AUTO_SUBMIT_PRODUCTS = {c.strip() for c in os.getenv("BB_AUTO_SUBMIT_PRODUCTS", "5000009155,5000085334").split(",") if c.strip()}
BB_MAX_TOTAL = float(os.getenv("BB_MAX_TOTAL", "750") or 750)   # Obergrenze Gesamtsumme inkl. Versand (€)
SUBMITTED = BASE / "submitted.json"   # merkt sich bestellte Produkte → nie doppelt bestellen
PRODUCTS_FILE = BASE / "products.json"   # Big-Bang-Produkt-IDs (code ↔ id ↔ Link) für Quicktask/!checkout
_products_lock = threading.Lock()


def hook(title, color, product, url=None, fields=None, desc=None, site="BigBang SI"):
    """Einheitliches Webhook-Embed im Bot-Stil (priv.huncho)."""
    from datetime import datetime, timezone
    e = {"author": {"name": "priv.huncho"}, "title": title, "color": color,
         "fields": [{"name": "Site", "value": site, "inline": True},
                    {"name": "Product", "value": (product or "–")[:250], "inline": True}] +
                   [{"name": k, "value": str(v)[:1000] or "–", "inline": inl} for k, v, inl in (fields or [])],
         "footer": {"text": "priv.huncho"}, "timestamp": datetime.now(timezone.utc).isoformat()}
    if url:
        e["url"] = url
    if desc:
        e["description"] = desc
    return e


GREEN, BLUE, YELLOW, RED_C = 0x2ECC71, 0x3498DB, 0xF1C40F, 0xE74C3C
MODE_TXT = {"0": "Manuell", "dry": "Dry-Run", "1": "Auto"}


def _site_mode(site):
    """Modus für diesen Job: Task-Zeile (CSV) > globaler Modus. !checkout nutzt immer den globalen Modus."""
    if site.get("force_submit") or "mode" not in site:
        return BB_AUTO_SUBMIT
    return site["mode"]


def _bb_will_submit(site, code):
    """Wird für dieses Produkt automatisch 'Oddaj naročilo' geklickt (Modus AN)?"""
    if site.get("force_submit"):
        return BB_AUTO_SUBMIT == "1"
    if "mode" in site:
        return site["mode"] == "1"
    return BB_AUTO_SUBMIT == "1" and bool(site.get("auto_submit") or code in BB_AUTO_SUBMIT_PRODUCTS)


def load_products():
    import json as _json
    try:
        return _json.loads(PRODUCTS_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def remember_product(item, url=None, name=None):
    """Speichert id/code/shopping_cart_code/Link eines Big-Bang-Produkts in products.json (nur bei Änderung)."""
    import json as _json
    code = str(item.get("code") or "")
    if not code:
        return
    with _products_lock:
        data = load_products()
        old = data.get(code, {})
        new = dict(old)
        for k_src, k_dst in (("id", "id"), ("code", "code"), ("shopping_cart_code", "shopping_cart_code"), ("title", "name")):
            if item.get(k_src):
                new[k_dst] = str(item[k_src])
        if item.get("url_without_domain"):
            new["url"] = BB_HOME.rstrip("/") + item["url_without_domain"]
        elif url and not new.get("url"):
            new["url"] = url
        if name and not new.get("name"):
            new["name"] = name
        if new != old:
            new["updated"] = time.strftime("%Y-%m-%d %H:%M")
            data[code] = new
            PRODUCTS_FILE.write_text(_json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_bb(text):
    """Link, Artikelnummer (code, 10-stellig) oder Produkt-ID (Big-Bang-intern, 6–8-stellig) → Job-Daten."""
    t = text.strip().split()[0] if text.strip() else ""
    prods = load_products()
    m = re.search(r"izdelek-(\d+)", t)
    if m:
        code = m.group(1)
        return {"code": code, "url": t, "name": prods.get(code, {}).get("name") or t.rstrip("/").split("/")[-1][:60]}
    if re.fullmatch(r"\d{10}", t):
        p = prods.get(t, {})
        return {"code": t, "url": p.get("url") or f"{BB_HOME}izdelek-{t}/", "name": p.get("name") or f"Artikel {t}"}
    if re.fullmatch(r"\d{5,9}", t):
        for code, p in prods.items():
            if str(p.get("id")) == t:
                return {"code": code, "url": p.get("url") or f"{BB_HOME}izdelek-{code}/", "name": p.get("name") or f"Artikel {code}"}
        return {"code": "", "bb_id": t, "url": BB_HOME, "name": f"Produkt-ID {t}"}
    return None


BB_ID_LOOKUP_JS = """async (id) => {
    const r = await fetch('/api/nuxtapi/catalog/products/', {method: 'POST', credentials: 'include',
        headers: {'content-type': 'application/json'}, body: JSON.stringify({id: [String(id)], only_available: false, limit: 5,
        response_fields: ['id', 'code', 'title', 'shopping_cart_code', 'is_available', 'available_qty', 'url_without_domain']})});
    const j = await r.json().catch(() => ({}));
    return (((j.data || {}).items) || []).find(i => String(i.id) === String(id)) || null;
}"""


def _launch(pw, headless):
    PROFILE.mkdir(parents=True, exist_ok=True)
    kwargs = dict(headless=headless, no_viewport=not headless, locale="sl-SI")
    if headless:
        kwargs["viewport"] = {"width": 1366, "height": 900}
    try:
        return pw.chromium.launch_persistent_context(str(PROFILE), channel="chrome", **kwargs)
    except Exception:  # noqa: BLE001
        return pw.chromium.launch_persistent_context(str(PROFILE), **kwargs)


BB_LIGHT = os.getenv("BB_LIGHT", "1").strip() != "0"   # Bilder/Schriften/Tracker im Cart-Fenster blockieren
_BLOCK_FILES = re.compile(r"\.(png|jpe?g|webp|avif|gif|svg|ico|woff2?|ttf|otf|eot|mp4|webm)(\?|$)", re.I)
_BLOCK_HOSTS = re.compile(r"(google-analytics|googletagmanager|doubleclick|googlesyndication|googleadservices|facebook\.(net|com)|"
                          r"connect\.facebook|hotjar|clarity\.ms|tiktok|criteo|bing\.com|bat\.bing|pinterest|linkedin|"
                          r"taboola|outbrain|adform|onesignal|exponea|bloomreach|smartlook|mouseflow|yandex|nr-data|newrelic)", re.I)


def _lighten(ctx, log=print):
    """Nicht nötige Dateien gar nicht erst laden → Seiten (v.a. die Bestellübersicht) bauen sich deutlich schneller auf."""
    if not BB_LIGHT:
        return
    try:
        ctx.route(_BLOCK_FILES, lambda route: route.abort())
        log("  ⚡ Light-Mode: Bilder und Schriften im Cart-Fenster blockiert (Skripte laufen normal)")
    except Exception as e:  # noqa: BLE001
        log(f"  ⚡ Light-Mode nicht aktiv ({str(e).splitlines()[0][:80]})")


def _bb_open_overview(page, timeout=20000):
    """Bestellübersicht öffnen und nur warten, bis sie bedienbar ist (Button da + Seite 'hydriert')."""
    if "pregled-narocila" not in page.url:
        page.goto(BB_HOME + "webshop/pregled-narocila/", wait_until="commit", timeout=30000)
    page.wait_for_selector("text=Oddaj naročilo", timeout=timeout)
    try:   # Nuxt/Vue fertig verdrahtet → Klicks wirken sofort
        page.wait_for_function("() => { const r = document.querySelector('#__nuxt'); return !!(r && r.__vue_app__) "
                               "|| !!document.querySelector('input[name=payment]:checked'); }", timeout=6000)
    except Exception:  # noqa: BLE001
        pass


def _sync_playwright():
    try:
        from patchright.sync_api import sync_playwright
    except ImportError:
        from playwright.sync_api import sync_playwright
    return sync_playwright


CF_TITLES = ("trenutek", "just a moment", "un momento", "chvíľu", "chvilku", "einen moment", "attention required")


def _is_challenge(page):
    try:
        title = (page.title() or "").lower()
        if any(t in title for t in CF_TITLES):
            return True
        html = page.content().lower()
        return "challenges.cloudflare.com" in html and "add-to-cart" not in html and "header-cart-link" not in html
    except Exception:  # noqa: BLE001
        return False


def _pass_challenge(page, log=None, max_s=25):
    """Wartet, bis Cloudflare die Prüfung selbst durchwinkt (klappt im sichtbaren Browser meist in 2–8 s)."""
    if not _is_challenge(page):
        return True
    if log:
        log("  🛒 Cloudflare-Prüfung … warte")
    t0 = time.time()
    while time.time() - t0 < max_s:
        page.wait_for_timeout(1000)
        if not _is_challenge(page):
            page.wait_for_timeout(800)
            return True
    return False


def _header_info(page):
    """Was steht oben rechts? Nach dem Login verschwindet 'Prijava' bzw. wird durch Name/Account ersetzt."""
    try:
        return page.evaluate("""() => {
            const el = document.querySelector('[data-testid="header-login"]');
            const acc = [...document.querySelectorAll('[data-testid]')]
                .map(e => e.getAttribute('data-testid'))
                .filter(t => /user|account|profile|racun|customer/i.test(t));
            return {login: el ? (el.innerText || '').trim() : null, account: acc.slice(0, 5)};
        }""")
    except Exception:  # noqa: BLE001
        return {"login": None, "account": []}


def _logged_in(page):
    if _is_challenge(page):
        return False
    if not page.query_selector('[data-testid="header-cart-link"]'):
        return False  # keine echte mimovrste-Seite geladen
    info = _header_info(page)
    txt = (info.get("login") or "").lower()
    if "prijava" in txt:
        return False
    return True  # kein "Prijava" mehr im Header → eingeloggt


def _cart_row_status(page, slug, pname):
    """Sucht im Warenkorb die Zeile zum Produkt (per Link ODER Produktname) und liest den Reservierungsstatus."""
    return page.evaluate("""([slug, pname]) => {
        const norm = s => (s || '').toLowerCase().replace(/\\s+/g, ' ').trim();
        const key = norm(pname).slice(0, 40);
        const status = t => {
            const m = t.match(/Rezervirano še\\s*(\\d{1,2}:\\d{2})/i);
            if (m) return {state: 'reserved', time: m[1]};
            if (/rezervacija je potekla|naro[čc]ite zdaj/i.test(t)) return {state: 'expired'};
            return null;
        };
        // Startpunkte: Links mit Slug + Elemente, deren eigener Text den Produktnamen enthält
        const starts = [...document.querySelectorAll('a[href]')].filter(a => slug && a.href.includes(slug));
        if (key) {
            for (const el of document.querySelectorAll('a, span, div, p, h2, h3, h4')) {
                if (el.children.length <= 2 && norm(el.innerText).startsWith(key)) starts.push(el);
            }
        }
        for (const s of starts) {
            let el = s;
            for (let i = 0; i < 12 && el; i++, el = el.parentElement) {
                const st = status(el.innerText || '');
                if (st) return {found: true, via: 'row', ...st};
            }
        }
        const body = document.body.innerText || '';
        const nameOnPage = key && norm(body).includes(key);
        return {found: !!(starts.length || nameOnPage), state: 'unknown',
                anyReserved: /Rezervirano še/i.test(body), nameOnPage: !!nameOnPage};
    }""", [slug, pname])


def _verify_cart(page, url, pname=""):
    """Prüft im Warenkorb die Zeile dieses Produkts. Erfolg bei 'Rezervirano še MM:SS'."""
    slug = url.split("?")[0].rstrip("/").split("/")[-1]
    page.goto(CART_URL, wait_until="domcontentloaded", timeout=30000)
    t0 = time.time()
    last = {"state": "missing"}
    while time.time() - t0 < 15:
        page.wait_for_timeout(1000)
        try:
            last = _cart_row_status(page, slug, pname)
        except Exception:  # noqa: BLE001
            continue
        if last.get("state") == "reserved":
            return True, "im Warenkorb reserviert", last.get("time")
        if last.get("state") == "expired":
            break
    # Fallback: Produktname steht im Warenkorb und irgendwo läuft eine Reservierung → als Erfolg werten
    if last.get("state") == "unknown" and last.get("nameOnPage") and last.get("anyReserved"):
        return True, "im Warenkorb (Name + Reservierung gefunden)", None
    try:
        dbg = BASE / "cart-debug"
        dbg.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (dbg / f"cart-{stamp}.html").write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(dbg / f"cart-{stamp}.png"), full_page=True)
    except Exception:  # noqa: BLE001
        pass
    if last.get("state") == "expired":
        return False, "im Warenkorb, aber 'Rezervacija je potekla' – im Warenkorb 'Naročite zdaj' klicken", None
    return False, f"geklickt, Reservierung nicht zugeordnet ({last}) – bitte Warenkorb prüfen", None


BB_HOME = "https://www.bigbang.si/"
BB_CART_URL = "https://www.bigbang.si/webshop/"


def _cart_mimovrste(page, site, log):
    url, name = site["url"], site["name"]
    ok, detail = False, ""
    shot = None
    clicked = False
    reserved = None
    for attempt in range(3):
        if clicked:
            break
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            _pass_challenge(page, log, max_s=20)
            try:
                page.wait_for_selector(BUTTON, state="attached", timeout=7000)
            except Exception:  # noqa: BLE001
                pass
            # Alle Haupt-Buttons prüfen (mimovrste hat mehrere, z.B. versteckte Sticky-Leiste) –
            # den sichtbaren nehmen, sonst Fallback per Button-Text; Zubehör-Buttons (compact-add-to-cart) nie.
            res = page.evaluate("""() => {
                const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
                // Desktop-Button im Info-Block zuerst, danach die Sticky-Leiste fürs Handy (auf Desktop versteckt)
                let cands = [...document.querySelectorAll('[data-testid="detail-info-col"] [data-testid="add-to-cart-button"]'),
                             ...document.querySelectorAll('[data-testid="mobile-sticky-bar"] [data-testid="add-to-cart-button"]'),
                             ...document.querySelectorAll('[data-testid="add-to-cart-button"]')];
                cands = [...new Set(cands)];
                if (!cands.length) cands = [...document.querySelectorAll('button')].filter(b =>
                    /^(dodaj )?v ko[šs]arico$/i.test((b.innerText || '').trim()) &&
                    b.getAttribute('data-testid') !== 'compact-add-to-cart' && !b.closest('[class*=xsell]'));
                const live = cands.filter(b => !b.disabled);
                const btn = live.find(vis) || live[0];
                const body = document.body.innerText.toLowerCase();
                if (!btn) return {clicked: false, n: cands.length,
                    oos: /zanima me|ni na zalogi|razprodano/.test(body),
                    cf: /trenutek|just a moment|un momento/.test(document.title.toLowerCase()) || /challenges\\.cloudflare\\.com|cf-challenge/.test(document.documentElement.innerHTML.toLowerCase()),
                    title: document.title};
                const h1 = document.querySelector('h1');
                btn.scrollIntoView({block: 'center'});
                btn.click();
                return {clicked: true, n: cands.length, visible: vis(btn), name: h1 ? h1.innerText.trim() : ''};
            }""")
            if not res.get("clicked"):
                if res.get("cf"):
                    detail = "Cloudflare-Prüfseite statt Produktseite"
                elif res.get("oos"):
                    detail = "Seite zeigt schon wieder ausverkauft (Zanima me) – Drop war zu kurz"
                else:
                    detail = f"kein Warenkorb-Button gefunden ({res.get('n')} Kandidaten, Titel: {res.get('title', '')[:60]})"
                time.sleep(1)
                continue
            # Ab hier NIE wieder klicken – nur noch prüfen (sonst landen mehrere Stück im Warenkorb)
            clicked = True
            page.wait_for_timeout(2500)
            ok, detail, reserved = _verify_cart(page, url, res.get("name") or "")
            break
        except Exception as e:  # noqa: BLE001
            detail = str(e).splitlines()[0][:150]
        time.sleep(1)
    if not ok:
        try:
            dbg = BASE / "cart-debug"
            dbg.mkdir(exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            shot = dbg / f"fail-{stamp}.png"
            page.screenshot(path=str(shot), full_page=False)
            (dbg / f"fail-{stamp}.html").write_text(page.content(), encoding="utf-8")
        except Exception:  # noqa: BLE001
            shot = None
    return ok, clicked, detail, reserved, shot, CART_URL


_notify_ref = [None]
_relogin_evt = threading.Event()   # L im Bot (Enter) nach dem Start → Login sofort neu prüfen


def _bb_session_ok(page):
    """Echte Login-Prüfung: 'Meine Bestellungen' ist nur eingeloggt erreichbar. Leitet Big Bang auf
    /uporabnik/login/ (bzw. prijava/Keycloak) um → ausgeloggt. True/False, None = gerade nicht prüfbar."""
    try:
        if "www.bigbang.si" not in (page.url or ""):
            return None   # Fenster steht z.B. auf der Login-Seite (auth.bigbang.si)
        r = page.evaluate("""async () => {
            try { const r = await fetch('/uporabnik/narocila/', {credentials: 'include', cache: 'no-store'});
                  return {url: r.url.split('?')[0], st: r.status}; } catch (e) { return null; } }""")
        if not r:
            return None
        u = r.get("url", "")
        if any(x in u for x in ("/uporabnik/login", "/webshop/prijava", "auth.bigbang.si")):
            return False
        return True if r.get("st") == 200 else None
    except Exception:  # noqa: BLE001
        return None


def _bb_require_login(page, log, where="Checkout", notify=None):
    """Sperre: kehrt erst zurück, wenn das Cart-Fenster WIRKLICH eingeloggt ist (oder 'skip').
    Erst Auto-Login, sonst warten, bis du im Cart-Fenster einloggst (L im Bot prüft sofort, sonst alle 5s)."""
    ok = _bb_session_ok(page)
    if ok:
        return True
    _last_autologin[0] = 0.0
    if _bb_auto_login(page, log) and _bb_session_ok(page):
        return True
    log(f"  ⛔ Big Bang nicht eingeloggt – {where} PAUSIERT. Im Cart-Fenster einloggen, dann im Bot L drücken.")
    if notify:
        try:
            notify(content=f"⛔ Big Bang: Cart-Fenster nicht eingeloggt – {where} pausiert, bitte einloggen")
        except Exception:  # noqa: BLE001
            pass
    try:
        if "www.bigbang.si" not in (page.url or "") or "login" not in (page.url or ""):
            page.goto(BB_HOME + "uporabnik/login/", wait_until="domcontentloaded", timeout=30000)
    except Exception:  # noqa: BLE001
        pass
    t_last = time.time()
    _status.pop("_skip", None)
    _relogin_evt.clear()
    while True:
        forced = _relogin_evt.wait(5)
        _relogin_evt.clear()
        if _status.get("_skip"):
            log("  ⚠️ Login übersprungen (skip) – Checkout kann an der Anmeldung scheitern")
            return False
        st = _bb_session_ok(page)
        if st:
            try:
                page.goto(BB_HOME, wait_until="domcontentloaded", timeout=30000)
                page.evaluate(BB_FAST_JS, ["", None, _load_billing(), False, 1, None, []])
            except Exception:  # noqa: BLE001
                pass
            log("  ✅ Cart-Fenster eingeloggt – geht weiter")
            return True
        if forced:
            log("  ⛔ Noch nicht eingeloggt (Big Bang leitet auf die Anmeldung um) – bitte im Cart-Fenster einloggen")
        elif time.time() - t_last > 120:
            t_last = time.time()
            log(f"  ⛔ Warte weiter auf Login – {where} pausiert")


def _bb_logged_in(page, tries=6):
    last = "keine Antwort"
    """True = eingeloggt. Entscheidend ist, was die geladene Seite zeigt: oben 'Moj profil' = eingeloggt,
    oben 'Prijavi se' = ausgeloggt. Die Schnittstelle allein kann veraltet sein (alter Tab kennt noch den Login)."""
    for _ in range(tries):
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            r = page.evaluate("""async () => {
                const head = (document.querySelector('header') || document.body).innerText.toLowerCase();
                let j = null;
                try { j = await (await fetch('/hapi/latest/auth/is-login/', {credentials: 'include'})).json(); } catch (e) {}
                const d = (j || {}).data || j || {};
                const uid = d.user_id || d.userId || d.id || (d.user || {}).id || null;
                return {head: head.slice(0, 3000), uid: uid, api: !!j, raw: j};
            }""")
            head = (r or {}).get("head", "")
            api_ok, uid = bool((r or {}).get("api")), (r or {}).get("uid")
            last = f"api={'ja' if api_ok else 'nein'} uid={uid} raw={str((r or {}).get('raw'))[:160]} header={head[:80]!r}"
            if "moj profil" in head or (api_ok and uid):
                real = _bb_session_ok(page)
                if real is False:   # Schnittstelle kennt den Nutzer, Big Bang verlangt aber Anmeldung
                    last = f"Sitzung abgelaufen (Seiten leiten auf Login um), api uid={uid}"
                    break
                return True
            # Achtung: Das Server-HTML enthält immer 'Prijavi se', erst nach dem Laden der Skripte zeigt der
            # Header den echten Zustand. Deshalb 'Prijavi se' nur glauben, wenn die Schnittstelle das bestätigt.
            if "prijavi se" in head and api_ok and not uid:
                return False
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(1500)
    try:
        _log_ref[0](f"  🔑 Login-Prüfung negativ: {last}")
    except Exception:  # noqa: BLE001
        pass
    return False   # lieber einmal zu oft nach Login fragen als fälschlich "eingeloggt" melden


def _bb_account_email(page):
    """E-Mail des gerade eingeloggten Big-Bang-Kontos (aus Login-/Kunden-Schnittstelle) oder None."""
    try:
        return page.evaluate("""async () => {
            const find = (o, d) => { if (!o || d > 5) return null;
                if (typeof o === 'string') return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(o) ? o : null;
                if (typeof o === 'object') { for (const k of Object.keys(o)) { const r = find(o[k], d + 1); if (r) return r; } }
                return null; };
            for (const u of ['/hapi/latest/auth/is-login/', '/hapi/latest/customer/']) {
                try { const j = await (await fetch(u, {credentials: 'include'})).json(); const e = find(j, 0); if (e) return e; } catch (e) {}
            }
            return null; }""")
    except Exception:  # noqa: BLE001
        return None


def _bb_right_account(page, log=print):
    """Prüft, ob das Cart-Fenster mit dem Account der Task-Datei (BB_EMAIL) eingeloggt ist.
    Falscher Account → Sitzung löschen und False zurück (dann greift der Auto-Login)."""
    if not BB_EMAIL:
        return True
    cur = (_bb_account_email(page) or "").strip().lower()
    if not cur:
        log(f"  🔑 Konto-Abgleich: E-Mail nicht lesbar – nehme Sitzung als {BB_EMAIL} an")
        return True
    if cur == BB_EMAIL.strip().lower():
        log(f"  🔑 Konto-Abgleich ✅ {cur}")
        return True
    log(f"  🔑 Konto-Abgleich ❌ eingeloggt als {cur}, Task will {BB_EMAIL} – logge aus und neu ein")
    try:
        page.context.clear_cookies()
    except Exception:  # noqa: BLE001
        pass
    _last_autologin[0] = 0.0
    return False


def _bb_auto_login(page, log=print):
    """Loggt im Cart-Fenster automatisch bei Big Bang ein (Zugangsdaten aus .env). True = danach eingeloggt."""
    if not (BB_AUTO_LOGIN and BB_EMAIL and BB_PASSWORD):
        return False
    if time.time() - _last_autologin[0] < 120:   # nicht im Sekundentakt probieren
        return False
    _last_autologin[0] = time.time()
    try:
        log("  🔑 Auto-Login bei Big Bang …")
        page.goto(BB_HOME + "uporabnik/login/", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector("#username", timeout=15000)
        page.fill("#username", BB_EMAIL)
        page.fill("#password", BB_PASSWORD)
        page.click("#kc-login")
        try:
            page.wait_for_url(lambda u: "auth.bigbang.si" not in u, timeout=20000)
        except Exception:  # noqa: BLE001
            err = page.evaluate("() => (document.querySelector('#input-error, .kc-feedback-text, .alert-error') || {}).innerText || ''")
            log(f"  🔑 Auto-Login fehlgeschlagen: {err.strip()[:120] or 'keine Weiterleitung (Captcha/Bestätigung?)'} – bitte im Fenster selbst einloggen")
            return False
        page.goto(BB_HOME, wait_until="domcontentloaded", timeout=30000)
        ok = _bb_logged_in(page)
        log("  🔑 Auto-Login " + ("✅ eingeloggt" if ok else "❌ nicht bestätigt – bitte im Fenster prüfen"))
        return ok
    except Exception as e:  # noqa: BLE001
        log(f"  🔑 Auto-Login Fehler: {str(e).splitlines()[0][:120]}")
        return False


def _cart_bigbang(page, site, log):
    """Big Bang: Warenkorb direkt über die Shop-Schnittstelle (wie der Button) – kein Klicken nötig."""
    url = site["url"]
    code = str(site.get("code") or "")
    if not code:
        m = re.search(r"izdelek-(\d+)", url)
        code = m.group(1) if m else ""
    scc = site.get("shopping_cart_code")
    ok, clicked, detail, shot = False, False, "", None
    if not page.url.startswith(BB_HOME):
        page.goto(BB_HOME, wait_until="domcontentloaded", timeout=30000)
        _pass_challenge(page, log, max_s=20)
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:  # noqa: BLE001
        pass
    for attempt in range(6):  # bis ~10 s nachfassen, falls Bestand erst Sekunden später freigeschaltet ist
        try:
            res = _bb_add(page, code, scc)
        except Exception as e:  # noqa: BLE001
            if "context was destroyed" in str(e) or "navigation" in str(e):
                page.wait_for_timeout(1200)
                continue
            raise
        clicked = clicked or bool(res.get("added"))
        log(f"    [BB-Cart] Versuch {attempt + 1}: {res}")
        if res.get("added"):
            ok, detail = True, f"im Warenkorb (Menge {res.get('qty')}, Shop-Bestand {res.get('avail')})"
            break
        detail = f"Big Bang lehnt ab: {res.get('why')}"
        page.wait_for_timeout(1700)
    if not ok:
        try:
            dbg = BASE / "cart-debug"
            dbg.mkdir(exist_ok=True)
            shot = dbg / f"bb-fail-{time.strftime('%Y%m%d-%H%M%S')}.png"
            page.screenshot(path=str(shot))
        except Exception:  # noqa: BLE001
            shot = None
    return ok, clicked, detail, None, shot, BB_CART_URL


def _bb_add(page, code, scc):
    return page.evaluate("""async ([code, scc]) => {
            const j = async (u, o) => { const r = await fetch(u, Object.assign({credentials: 'include'}, o || {}));
                                        return {s: r.status, j: await r.json().catch(() => null)}; };
            if (!scc) {
                const p = await j('/api/nuxtapi/catalog/products/', {method: 'POST', headers: {'content-type': 'application/json'},
                    body: JSON.stringify({code: [code], only_available: false, limit: 5,
                        response_fields: ['code', 'shopping_cart_code', 'is_available', 'available_qty']})});
                const it = ((p.j || {}).data || {}).items || [];
                const hit = it.find(i => String(i.code) === code);
                if (!hit) return {added: false, why: 'Produkt (noch) nicht gelistet'};
                scc = hit.shopping_cart_code;
            }
            const a = await j('/hapi/latest/webshop/product/', {method: 'POST', headers: {'content-type': 'application/json'},
                body: JSON.stringify([{shopping_cart_code: scc, quantity: 1, services: []}])});
            const d = (a.j || {}).data || {};
            return {added: !!(a.j && a.j.success && /success_added/.test(d.label_name || '')), why: d.label_name || ('HTTP ' + a.s),
                    qty: d.new_qty, avail: d.available_qty, scc};
        }""", [code, scc])


BB_FAST_JS = """async ([code, scc, cfg, doCart, want, pid, extra]) => {
    const J = async (u, o) => { const r = await fetch(u, Object.assign({credentials: 'include'}, o || {}));
                                return await r.json().catch(() => ({success: false, http: r.status})); };
    const P = (u, b) => J(u, {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(b)});
    const out = {added: false};
    const doAdd = doCart === true || doCart === 1;   // 2 = Precart: Artikel liegt schon im Warenkorb
    if (doAdd) {
        want = Math.max(1, Number(want) || 1);   // max. Stückzahl laut Task-Zeile ("menge")
        let avail = null, cap = null;
        if (!scc || want > 1) {
            const p = await P('/api/nuxtapi/catalog/products/', {code: [code], only_available: false, limit: 5,
                               response_fields: ['code', 'shopping_cart_code', 'is_available', 'available_qty', 'maximum_qty']});
            const hit = (((p || {}).data || {}).items || []).find(i => String(i.code) === code);
            if (!hit) return Object.assign(out, {why: 'Produkt (noch) nicht gelistet'});
            scc = scc || hit.shopping_cart_code;
            avail = Number(hit.available_qty || 0) || null;
            cap = Number(hit.maximum_qty || 0) || null;   // Höchstmenge pro Bestellung (0 = kein Limit)
        }
        let q = Math.min(want, avail || want, cap || want);
        out.cap = cap;
        const add = (n) => P('/hapi/latest/webshop/product/', [{shopping_cart_code: scc, quantity: n, services: []}]);
        let a = await add(q);
        let d = (a || {}).data || {};
        const ok = (x) => !!(x && x.success && /success_added/.test(((x || {}).data || {}).label_name || ''));
        if (!ok(a) && q > 1) {   // Shop lehnt die Menge ab → mit verfügbarer Menge bzw. 1 Stück nochmal
            const av = Number(d.available_qty || 0);
            q = (av > 0 && av < q) ? av : 1;
            a = await add(q);
            d = (a || {}).data || {};
        }
        // Big Bang nimmt beim Hinzufügen JEDE Menge an – liegt mehr drin als im Webshop verfügbar, auf den Bestand kürzen
        const av2 = Number(d.available_qty || 0);
        if (ok(a) && av2 > 0 && Number(d.new_qty || q) > av2) {
            await J('/hapi/latest/webshop/product/', {method: 'DELETE', headers: {'content-type': 'application/json'},
                                                      body: JSON.stringify([{shopping_cart_code: scc}])});
            q = Math.min(q, av2);
            a = await add(q);
            d = (a || {}).data || {};
            out.trimmed = true;
        }
        out.added = ok(a);
        out.why = d.label_name || ('HTTP ' + (a || {}).http); out.qty = d.new_qty; out.avail = d.available_qty; out.scc = scc;
        out.want = want; out.qty_req = q;
        if (!out.added) return out;
    }
    // Kundendaten aus dem Konto: beim Aufwärmen zwischengespeichert → beim Drop keine Warenkorb-Abfrage nötig
    let cu = doCart ? window.__bbcu : null;
    if (!cu) {
        const cart = await J('/hapi/latest/webshop/cart/');
        cu = (cart.data || {}).customer || {};
        if ((cu.address || {}).street) window.__bbcu = cu;
    }
    let ad = cu.address || {};
    if (cfg.ship && cfg.ship.street) {   // Lieferadresse aus profiles.csv (liefer_*) statt aus dem Konto
        cu = Object.assign({}, cu, {first_name: cfg.ship.first_name || cu.first_name, last_name: cfg.ship.last_name || cu.last_name,
                                    phone: cfg.ship.phone || cu.phone});
        ad = {street: cfg.ship.street, zipcode: cfg.ship.zipcode, city: cfg.ship.city, country: cfg.ship.country || ad.country || '3'};
    }
    if (!(ad.street && ad.zipcode)) return Object.assign(out, {customer_ok: false, why_customer: 'keine Lieferadresse (Konto oder profiles.csv)'});
    const cbody = {
        b_country: cfg.country_id, country: ad.country || '3', email: cu.email, phone: cu.phone,
        first_name: cu.first_name, last_name: cu.last_name, address: ad.street,
        zipcode: ad.zipcode, city: ad.city, location: `${ad.zipcode} ${ad.city}`,
        b_same_as_shipping: false, b_r1: false, b_company_oib: '',
        b_first_name: cfg.first_name, b_last_name: cfg.last_name, b_address: cfg.address,
        b_zipcode: cfg.zipcode, b_city: cfg.city, b_location: `${cfg.zipcode} ${cfg.city}`,
        b_phone: cu.phone, b_company_name: '', b_company_address: '', b_company_zipcode: '', b_company_city: '',
        _change_fields: 'first_name:max_length=20,last_name:max_length=30,b_first_name:max_length=20,b_last_name:max_length=30,phone:type=tel,b_phone:type=tel,b_company_oib:type=tel',
        lang: 'si'};
    if (cfg.same) {   // Profil "konto": Rechnung = Lieferadresse aus dem Big-Bang-Konto
        Object.assign(cbody, {b_same_as_shipping: true, b_country: ad.country || '3', b_first_name: cu.first_name,
            b_last_name: cu.last_name, b_address: ad.street, b_zipcode: ad.zipcode, b_city: ad.city,
            b_location: `${ad.zipcode} ${ad.city}`});
    }
    // Rechnung → Zahlung nacheinander (gleicher Endpunkt), Versand parallel dazu
    const custPay = (async () => {
        const c = await P('/hapi/latest/customer/?type=webshop.customer', cbody);
        let pay = null;
        if (doCart && pid) pay = await P('/hapi/latest/customer/', {payment: String(pid), payment_option_id: 0, cc_installments: 1, lang: 'si'});
        return [c, pay];
    })();
    let shippingReq = Promise.resolve(null);
    if (doCart) {
        const codes = [...new Set([...(extra || []), scc].filter(Boolean))];
        shippingReq = J('/hapi/latest/webshop/parcel-shipping/', {method: 'PUT', headers: {'content-type': 'application/json'},
            body: JSON.stringify({shipping_id: String(cfg.shipping_id || '9'), shopping_cart_codes: codes, shipping_data: {}, lang: 'si'})});
    }
    const [[c, pay], sh] = await Promise.all([custPay, shippingReq]);
    out.customer_ok = !!(c && c.success); out.why_customer = ((c || {}).data || {}).label_name;
    if (doCart) {
        out.shipping_ok = !!(sh && sh.success); out.why_shipping = ((sh || {}).data || {}).label;
        out.pay_ok = !!(pay && pay.success && /success_saved/.test(((pay || {}).data || {}).label_name || ''));
    }
    return out;
}"""


TASK_FILE = None    # Pfad der laufenden Task-Datei (für Live-Änderungen während des Drops)
_task_mtime = [0.0]
DEFAULT_SITE = {}   # erste Task-Zeile (Profil, Zahlung, Versand, Limit) – setzt monitor.py im Task-Modus
TASK_SITES = {}     # Artikelnummer → Task-Zeile (für Quick Checkout desselben Produkts)


def _refresh_tasks(log=print):
    """Task-Datei neu einlesen, wenn sie gespeichert wurde → Menge/Limit/Bestellungen/Modus gelten sofort."""
    global DEFAULT_SITE
    if not TASK_FILE:
        return
    try:
        mt = Path(TASK_FILE).stat().st_mtime
        if mt == _task_mtime[0]:
            return
        first = _task_mtime[0] == 0.0
        _task_mtime[0] = mt
        if first:
            return
        import tasks as _tasks
        sites, errs = _tasks.load(TASK_FILE)
        for e in errs:
            log(f"  ⚠️ Task-Datei: {e}")
        if not sites:
            return
        for s_ in sites:
            old = TASK_SITES.get(str(s_.get("code")))
            if old is not None:
                for k in ("qty", "max_total", "max_orders", "mode", "payment_id", "shipping_id", "billing", "profile"):
                    if k in s_:
                        old[k] = s_[k]
        DEFAULT_SITE = TASK_SITES.get(str(sites[0].get("code")), DEFAULT_SITE)
        log("  🔄 Task-Datei neu geladen: " + ", ".join(
            f"{s_['name']} ×{s_.get('qty', 1)} ≤{s_.get('max_total', 0):.0f}€ {s_.get('max_orders', 1)} Best. "
            f"[{ {'0': 'AUS', 'dry': 'DRY', '1': 'AN'}.get(s_.get('mode'), '?') }]" for s_ in sites))
    except Exception as e:  # noqa: BLE001
        log(f"  ⚠️ Task-Datei neu laden fehlgeschlagen: {str(e)[:100]}")


def _load_billing():
    """Rechnungsprofil: aus der Task-Datei (profiles.csv). billing.json nur noch als Fallback für alte Setups."""
    if DEFAULT_SITE.get("billing"):
        return dict(DEFAULT_SITE["billing"])
    import json as _json
    try:
        return _json.loads((BASE / "billing.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"same": True}


# ---------- Big Bang: Zahlungsart (bestellt NIE – 'Oddaj naročilo' bleibt manuell) ----------
BB_PAYMENT_JS = """async (pid) => {
    const J = async (u, o) => { const r = await fetch(u, Object.assign({credentials: 'include'}, o || {}));
                                return await r.json().catch(() => ({success: false, http: r.status})); };
    // Gleicher Aufruf wie der Klick auf das Radio auf /webshop/pregled-narocila/
    const s = await J('/hapi/latest/customer/', {method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({payment: String(pid), payment_option_id: 0, cc_installments: 1, lang: 'si'})});
    const saved = !!(s && s.success && /success_saved/.test(((s || {}).data || {}).label_name || ''));
    const cart = await J('/hapi/latest/webshop/cart/');
    const sel = ((((cart.data || {}).cart || {}).payments || {}).selected || []).map(x => String(x.id));
    const avail = ((((cart.data || {}).cart || {}).payments || {}).available || []).map(x => String(x.id));
    return {saved, label: ((s || {}).data || {}).label_name || ('HTTP ' + (s || {}).http),
            selected: sel, available: avail.includes(String(pid))};
}"""


def _bb_debug_dump(page, tag, log):
    """Fehler-Dump ohne persönliche Daten: Screenshot mit geschwärzten Kundendaten + nur der Zahlungsblock als HTML."""
    try:
        dbg = BASE / "cart-debug"
        dbg.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        names = []
        try:
            names = [str(v) for k, v in _load_billing().items() if k in ("first_name", "last_name", "address", "city", "zipcode") and v]
        except Exception:  # noqa: BLE001
            pass
        info = page.evaluate(r"""(names) => {
            // alles Persönliche markieren: Mails, Telefon/PLZ/Nummern (>=3 Ziffern), Namen/Adresse aus billing + Profil
            const pats = [/@/, /\d{3,}/, /\+\d/];
            const words = names.map(n => n.toLowerCase());
            document.querySelectorAll('[data-bb-mask]').forEach(e => e.removeAttribute('data-bb-mask'));
            for (const e of document.querySelectorAll('body *')) {
                const own = [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' ').trim();
                if (!own) continue;
                const low = own.toLowerCase();
                if (pats.some(p => p.test(own)) || words.some(w => w && low.includes(w))) e.setAttribute('data-bb-mask', '1');
            }
            document.querySelectorAll('input:not([type=radio]):not([type=checkbox]), textarea').forEach(e => e.setAttribute('data-bb-mask', '1'));
            const radios = [...document.querySelectorAll('input[name="payment"]')];
            let box = radios[0] ? radios[0].parentElement : null;
            while (box && !radios.every(r => box.contains(r))) box = box.parentElement;
            const clean = h => h.replace(/\s+/g, ' ').replace(/(src|href|srcset)="[^"]*"/g, '$1="…"');
            return {path: location.pathname,
                    radios: radios.map(r => ({id: r.id, value: r.value, checked: r.checked})),
                    payment_html: box ? clean(box.outerHTML).slice(0, 20000) : null,
                    has_oddaj: [...document.querySelectorAll('button')].some(b => /Oddaj naročilo/.test(b.innerText))};
        }""", names)
        page.screenshot(path=str(dbg / f"bb-{tag}-{stamp}.png"), full_page=True,
                        mask=[page.locator("[data-bb-mask]")], mask_color="#000000")
        import json as _json
        (dbg / f"bb-{tag}-{stamp}.json").write_text(_json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        if info.get("payment_html"):
            (dbg / f"bb-{tag}-{stamp}.html").write_text(info["payment_html"], encoding="utf-8")
        log(f"    [BB-Zahlung] Debug: cart-debug/bb-{tag}-{stamp}.png/.json/.html (Kundendaten geschwärzt)")
    except Exception as e:  # noqa: BLE001
        log(f"    [BB-Zahlung] Debug-Dump fehlgeschlagen: {str(e).splitlines()[0][:100]}")


def _bb_set_payment(page, log, pid=None):
    """Setzt die Zahlungsart per Schnittstelle (wie der Radio-Klick). True = vom Warenkorb bestätigt."""
    BB_PAYMENT_ID = str(pid or globals()["BB_PAYMENT_ID"])   # noqa: N806 (pro Task überschreibbar)
    BB_PAYMENT_NAME = PAY_NAMES.get(BB_PAYMENT_ID, BB_PAYMENT_ID)  # noqa: N806
    if not BB_PAYMENT_ID:
        return True
    t0 = time.time()
    try:
        r = page.evaluate(BB_PAYMENT_JS, BB_PAYMENT_ID)
    except Exception as e:  # noqa: BLE001
        log(f"    [BB-Zahlung] Aktion: API POST /hapi/latest/customer/ payment={BB_PAYMENT_ID} → Fehler {str(e).splitlines()[0][:100]}")
        return False
    ok = r.get("saved") and BB_PAYMENT_ID in (r.get("selected") or [])
    log(f"    [BB-Zahlung +{time.time() - t0:3.1f}s] Aktion: API POST /hapi/latest/customer/ payment={BB_PAYMENT_ID} "
        f"({BB_PAYMENT_NAME}) → {r.get('label')}, Warenkorb-Auswahl {r.get('selected')}, angeboten: {r.get('available')} "
        f"→ {'✅' if ok else '⚠️ nicht bestätigt'}")
    return bool(ok)


def _bb_ensure_payment_on_overview(page, log, pid=None):
    """Auf /webshop/pregled-narocila/: prüft das Radio, klickt notfalls das Label (UI-Weg) und prüft erneut.
    Fasst 'Oddaj naročilo' NIE an."""
    BB_PAYMENT_ID = str(pid or globals()["BB_PAYMENT_ID"])   # noqa: N806
    BB_PAYMENT_NAME = PAY_NAMES.get(BB_PAYMENT_ID, BB_PAYMENT_ID)  # noqa: N806
    if not BB_PAYMENT_ID:
        return True
    sel = f'input[name="payment"][value="{BB_PAYMENT_ID}"]'
    try:
        _bb_open_overview(page)
        page.wait_for_selector(sel, state="attached", timeout=10000)
        if page.is_checked(sel):
            log(f"    [BB-Zahlung] Übersicht: '{BB_PAYMENT_NAME}' ist ausgewählt ✅ (keine Aktion nötig)")
            return True
        # Big Bang wählt auf der Übersicht standardmäßig Karte vor → Label direkt per JS anklicken (sofort, kein Warten
        # auf Animationen wie bei einem echten Mausklick). Das löst denselben Speicher-Aufruf aus wie der Klick.
        log(f"    [BB-Zahlung] Aktion: Klick auf label[for=field-payment-{BB_PAYMENT_ID}] ({BB_PAYMENT_NAME})")
        page.evaluate("(id) => { const l = document.querySelector(`label[for=\"field-payment-${id}\"]`); if (l) l.click(); }",
                      BB_PAYMENT_ID)
        try:
            page.wait_for_function("(s) => { const r = document.querySelector(s); return r && r.checked; }", arg=sel, timeout=3000)
        except Exception:  # noqa: BLE001
            page.click(f'label[for="field-payment-{BB_PAYMENT_ID}"]', timeout=5000)   # Fallback: echter Klick
        page.wait_for_timeout(300)
        dom_ok = page.is_checked(sel)
        api = page.evaluate("""async () => { const r = await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'});
            const j = await r.json().catch(() => ({}));
            return ((((j.data || {}).cart || {}).payments || {}).selected || []).map(x => String(x.id)); }""")
        ok = dom_ok and BB_PAYMENT_ID in api
        log(f"    [BB-Zahlung] nach Klick: Radio {'an' if dom_ok else 'aus'}, Warenkorb-Auswahl {api} → {'✅' if ok else '❌'}")
        if not ok:
            _bb_debug_dump(page, "payment", log)
        return ok
    except Exception as e:  # noqa: BLE001
        log(f"    [BB-Zahlung] ❌ Fehler auf der Übersicht: {str(e).splitlines()[0][:120]}")
        _bb_debug_dump(page, "payment", log)
        return False


def _bb_remove_after_dry(page, log, code=None):
    """Nach einem DRY-Durchlauf: Testartikel wieder raus (Precart-Artikel anderer Tasks bleiben drin)."""
    try:
        if code and PRECART:
            page.evaluate(BB_DROP_ITEM_JS, code)
            cr = {"removed": 1}
        else:
            cr = page.evaluate(BB_CLEAR_JS)
        _bb_carted.clear()
        log(f"    [BB-Bestellung] 🧹 DRY: Testartikel wieder aus dem Warenkorb genommen ({cr.get('removed', 0)})")
    except Exception as e:  # noqa: BLE001
        log(f"    [BB-Bestellung] 🧹 DRY: Warenkorb leeren fehlgeschlagen ({str(e).splitlines()[0][:80]})")


BB_DROP_ITEM_JS = """async (code) => {
    const c = await (await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'})).json().catch(() => ({}));
    const it = (((c.data || {}).parcels) || []).flatMap(p => p.items || []).find(i => String(i.code) === String(code));
    if (!it) return false;
    const r = await fetch('/hapi/latest/webshop/product/', {method: 'DELETE', credentials: 'include',
        headers: {'content-type': 'application/json'}, body: JSON.stringify([{shopping_cart_code: it.shopping_cart_code}])});
    return r.ok;
}"""


def _orders_load():
    import json as _json
    try:
        d = _json.loads(SUBMITTED.read_text(encoding="utf-8")) if SUBMITTED.exists() else {}
    except Exception:  # noqa: BLE001
        d = {}
    return {k: (v if isinstance(v, list) else [v]) for k, v in d.items()}   # alt: "code": "zeit" → Liste


def _orders_save(d):
    import json as _json
    SUBMITTED.write_text(_json.dumps(d, indent=1), encoding="utf-8")


def _order_key(code):
    """Schlüssel in submitted.json: pro Account zählen (gleicher Artikel darf auf jedem Konto 1× bestellt werden)."""
    email = (BB_EMAIL or "").strip().lower()
    return f"{email}|{code}" if email else str(code)


def _order_limit(site, code, log, tag):
    """True = Bestell-Limit dieses Tasks erreicht (Spalte 'bestellungen', Standard 1) – pro Account."""
    done = _orders_load().get(_order_key(code), [])
    mx = int(site.get("max_orders") or 1)
    if len(done) >= mx:
        log(f"    {tag} ⛔ {code} schon {len(done)}× bestellt (Task erlaubt {mx}) – bestelle NICHT nochmal. "
            f"Mehr erlauben: Spalte 'bestellungen' in der Task-Datei hochsetzen und speichern")
        return True
    return False


def _order_mark(code):
    d = _orders_load()
    d.setdefault(_order_key(code), []).append(time.strftime("%Y-%m-%d %H:%M:%S"))
    _orders_save(d)


def _order_unmark(code):
    d = _orders_load()
    k = _order_key(code)
    if d.get(k):
        d[k].pop()
        if not d[k]:
            d.pop(k)
    _orders_save(d)


BB_ORDER_JS = """async ([code, maxq, limit, pid, doPost]) => {
    const r = await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'});
    const txt = await r.text();
    let j; try { j = JSON.parse(txt); } catch (e) { return {ok: false, why: 'Warenkorb nicht lesbar'}; }
    const d = j.data || {}, cart = d.cart || {};
    const items = (d.parcels || []).flatMap(p => p.items || []).map(i => ({code: String(i.code), qty: Number(i.quantity)}));
    const pay = ((cart.payments || {}).selected || []).map(x => String(x.id));
    const total = Number((d.total || {}).total);
    const errs = [...(((cart.errors || {}).cart) || []), ...(((cart.errors || {}).items) || [])];
    const checks = {
        only: items.length === 1 && items[0].code === String(code) && items[0].qty >= 1 && items[0].qty <= maxq,
        pay: pay.length === 1 && pay[0] === String(pid) && String(pid) === '2',
        total: total > 0 && total <= limit,
        ready: !!cart.is_order_ready,
        noerr: errs.length === 0};
    const ok = Object.values(checks).every(Boolean);
    const info = {ok, checks, items, pay, total, errs: JSON.stringify(errs).slice(0, 300)};
    if (!ok || !doPost) return info;
    // gleicher Aufruf wie der Button 'Oddaj naročilo': kompletter Warenkorb an /webshop/order/
    const o = await fetch('/hapi/latest/webshop/order/', {method: 'POST', credentials: 'include',
        headers: {'content-type': 'application/json'}, body: txt});
    const oj = await o.json().catch(() => null);
    return Object.assign(info, {posted: true, status: o.status, res: oj});
}"""


def _bb_api_submit(page, site, code, log, send, view=None, t_start=None, t_ready=None, ship="Pošta"):
    """Bestellt über die Schnittstelle. Rückgabe: (status, text) – status: ordered / blocked / fallback / unclear."""
    import json as _json
    tag = "[BB-Bestellung]"
    t0 = time.time()
    if _order_limit(site, code, log, tag):
        return "blocked", "Bestell-Limit erreicht"
    maxq = int(site.get("qty") or 1)
    limit = float(site.get("max_total") or BB_MAX_TOTAL)
    pid = str(site.get("payment_id") or BB_PAYMENT_ID)
    pre = page.evaluate(BB_ORDER_JS, [code, maxq, limit, pid, False])   # erst nur prüfen
    names = {"only": f"nur dieses Produkt (max. {maxq} Stück)", "pay": "Zahlung Po predračunu", "total": f"Summe ≤ {limit:.0f} €",
             "ready": "Shop: Bestellung bereit", "noerr": "keine Fehler im Warenkorb"}
    ch = pre.get("checks") or {}
    log(f"    {tag} Prüfung (Schnittstelle): " + ", ".join(f"{'✅' if ch.get(k) else '❌'} {v}" for k, v in names.items())
        + f" | {pre.get('total', 0):.2f} €")
    if not pre.get("ok"):
        log(f"    {tag} Warenkorb {pre.get('items')} Fehler {pre.get('errs')} – nehme den Weg über die Bestellübersicht")
        return "fallback", "Prüfung über Schnittstelle nicht grün"
    _order_mark(code)   # vor dem Abschicken merken → nie öfter als erlaubt
    log(f"    {tag} Aktion: Bestellung über Schnittstelle abschicken ({pre['total']:.2f} €)")
    try:
        r = page.evaluate(BB_ORDER_JS, [code, maxq, limit, pid, True])
    except Exception as e:  # noqa: BLE001
        log(f"    {tag} ⚠️ Abschicken unklar ({str(e).splitlines()[0][:100]}) – NICHT nochmal bestellen")
        send(content="@everyone", embed=hook("Checkout unklar", YELLOW, site.get("name"), fields=[
            ("Status", "Bestellung abgeschickt, Antwort fehlt", False), ("Aktion", "Mails/Konto prüfen – NICHT nochmal bestellen", False)]))
        return "unclear", "Antwort fehlt"
    if not r.get("posted"):   # Prüfung im zweiten Durchlauf doch nicht grün → nichts gesendet
        _order_unmark(code)
        return "fallback", "Prüfung beim Abschicken nicht grün"
    res = r.get("res") or {}
    data = res.get("data") or {}
    if res.get("success") and "created_order" in str(data.get("label_name", "")):
        order_no = str(data.get("id_for_payment") or "")
        dt = time.time() - t0
        log(f"    {tag} ✅ Bestellung abgeschickt nach {dt:.1f}s über Schnittstelle (Nr. …{order_no[-3:]})")
        total_s = time.time() - (t_start or t0)
        n_done = len(_orders_load().get(code, []))
        mx = int(site.get("max_orders") or 1)
        send(content="@everyone", embed=hook("Successful Checkout! 🎉", GREEN, site.get("name"), url=site.get("url"), fields=[
            ("Total", f"{r['total']:.2f} €", True), ("Menge", str((r.get('items') or [{}])[0].get('qty', '?')), True),
            ("Order", f"||{order_no}||" if order_no else "siehe Mail", True),
            ("Payment", "Po predračunu (TRR)", True), ("Shipping", ship, True), ("Mode", "Auto (direkt)", True),
            ("Speed Warenkorb", f"{t_ready:.1f}s" if t_ready is not None else "–", True),
            ("Big Bang Bestellung", f"{dt:.1f}s", True), ("Gesamt", f"{total_s:.1f}s", True),
            ("Bestellungen", f"{n_done}/{'∞' if mx >= 99 else mx}", True), ("Task", site.get("name", "–"), True),
            ("Info", "Zahlungsdaten kommen per Mail – Frist 8 Tage", False)]))
        redirect = data.get("redirect_option")
        if redirect:   # wie der Browser: Weiterleitung abschließen (Bestätigungsseite)
            try:
                tgt = view or page
                tgt.goto(redirect, wait_until="commit", timeout=20000)
                tgt.wait_for_url("**/webshop/hvala/**", timeout=25000)
                log(f"    {tag} 🧾 Danke-Seite erreicht ({time.time() - t0:.1f}s)")
            except Exception as e:  # noqa: BLE001
                log(f"    {tag} 🧾 Bestätigungsseite nicht geladen ({str(e).splitlines()[0][:80]}) – Bestellung steht trotzdem")
        return "ordered", f"bestellt (Nr. {order_no or '?'})"
    # Shop hat explizit abgelehnt → es wurde nichts angelegt
    _order_unmark(code)
    log(f"    {tag} ↩️ Shop lehnt Bestellung über Schnittstelle ab ({str(res)[:150]}) – nehme den Button-Weg")
    return "fallback", "Schnittstelle abgelehnt"


def _bb_submit_order(page, site, code, log, send, _retry=False):
    """Klickt 'Oddaj naročilo' genau EINMAL – nur wenn alle Sicherheitsprüfungen grün sind.
    Rückgabe: (status, text) mit status in {"off", "dry", "blocked", "ordered", "unclear"}."""
    import json as _json
    mode = _site_mode(site)
    if mode not in ("1", "dry"):
        return "off", "Auto-Bestellen aus"
    if mode == "1" and not _bb_will_submit(site, code):
        return "off", "Produkt nicht in BB_AUTO_SUBMIT_PRODUCTS"
    limit = float(site.get("max_total") or BB_MAX_TOTAL)
    tag = "[BB-Bestellung]"
    if mode == "1" and _order_limit(site, code, log, tag):
        return "blocked", "Bestell-Limit erreicht"
    try:
        if "pregled-narocila" not in page.url:
            return "blocked", "nicht auf der Bestellübersicht"
        st = page.evaluate("""async () => {
            const j = await (await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'})).json().catch(() => ({}));
            const d = j.data || {};
            const items = (d.parcels || []).flatMap(p => p.items || []).map(i => ({code: String(i.code), qty: Number(i.quantity)}));
            const pay = ((((d.cart || {}).payments || {}).selected) || []).map(x => String(x.id));
            const ship = (d.parcels || []).map(p => JSON.stringify(p.shipping || p.selected_shipping || '')).join(' ');
            return {items, pay, total: Number((d.total || {}).total), radio: !!(document.querySelector('input[name="payment"][value="2"]') || {}).checked,
                    button: !![...document.querySelectorAll('button')].find(b => /^\\s*Oddaj naročilo\\s*$/.test(b.innerText)),
                    post: /po pošti/i.test(document.body.innerText)};
        }""")
    except Exception as e:  # noqa: BLE001
        log(f"    {tag} ⛔ Prüfung fehlgeschlagen: {str(e).splitlines()[0][:100]}")
        return "blocked", "Prüfung fehlgeschlagen"
    checks = {
        f"nur dieses Produkt im Warenkorb (max. {int(site.get('qty') or 1)} Stück)":
            len(st["items"]) == 1 and st["items"][0]["code"] == code and 1 <= st["items"][0]["qty"] <= int(site.get("qty") or 1),
        "Zahlung Po predračunu (keine Karte)": st["pay"] == ["2"] and st["radio"],
        "Versand per Post": st["post"],
        f"Summe {st['total']:.2f} € ≤ {limit:.0f} €": 0 < st["total"] <= limit,
        "Button 'Oddaj naročilo' da": st["button"],
    }
    bad = [k for k, v in checks.items() if not v]
    log(f"    {tag} Prüfung: " + ", ".join(f"{'✅' if v else '❌'} {k}" for k, v in checks.items()))
    if bad:
        if any("Warenkorb" in b for b in bad):
            log(f"    {tag} Warenkorb-Inhalt: {st['items']}")
        _bb_debug_dump(page, "submit-blocked", log)
        if mode == "dry":
            _bb_remove_after_dry(page, log, code)
        send(content="@everyone", embed=hook("Auto-Checkout gestoppt", RED_C, site.get("name"), fields=[
            ("Grund", ", ".join(bad), False), ("Total", f"{st['total']:.2f} €", True),
            ("Aktion", "Im Cart-Fenster prüfen und 'Oddaj naročilo' selbst klicken", False)]))
        return "blocked", "Prüfung: " + ", ".join(bad)
    if mode == "dry":
        log(f"    {tag} 🧪 DRY-RUN: alles grün – WÜRDE jetzt 'Oddaj naročilo' klicken ({st['total']:.2f} €). Klicke NICHT.")
        _bb_remove_after_dry(page, log, code)
        return "dry", f"Dry-Run ok ({st['total']:.2f} €)"
    # Vor dem Klick merken → selbst bei Absturz nie ein zweites Mal klicken
    _order_mark(code)
    t0 = time.time()
    log(f"    {tag} Aktion: Klick auf button 'Oddaj naročilo' ({st['total']:.2f} €)")
    captured = []   # Anfragen beim Abschicken mitschreiben (geschwärzt) → für späteren Backend-Checkout

    def _cap_req(req):
        try:
            if "bigbang.si" in req.url and req.method in ("POST", "PUT", "PATCH") and "/hapi/" in req.url:
                body = re.sub(r'("(?:email|phone|b_phone|first_name|last_name|b_first_name|b_last_name|address|b_address|'
                              r'zipcode|b_zipcode|city|b_city|location|b_location)"\s*:\s*)"[^"]*"', r'\1"***"', req.post_data or "")
                captured.append({"t": round(time.time() - t0, 2), "method": req.method, "url": req.url.split("?")[0], "body": body[:3000]})
        except Exception:  # noqa: BLE001
            pass

    order_hit = {}

    def _cap_res(res):
        try:
            if res.request.method == "POST" and res.url.split("?")[0].endswith("/webshop/order/"):
                try:
                    oj = res.json()
                    if oj.get("success") and "created_order" in str((oj.get("data") or {}).get("label_name", "")):
                        order_hit["no"] = str((oj.get("data") or {}).get("id_for_payment") or "")
                except Exception:  # noqa: BLE001
                    pass
            for c in captured:
                if c["url"] == res.url.split("?")[0] and "status" not in c:
                    c["status"] = res.status
                    txt = res.text()[:1500]
                    c["response"] = re.sub(r'\d{6,}', '######', txt)
                    break
        except Exception:  # noqa: BLE001
            pass
    page.on("request", _cap_req)
    page.on("response", _cap_res)
    page.get_by_role("button", name="Oddaj naročilo", exact=True).first.click(timeout=5000)
    t_click = time.time()
    while time.time() - t_click < 25:   # Erfolg sofort an der Antwort von Big Bang erkennen, nicht an der Danke-Seite
        if order_hit or "pregled-narocila" not in page.url:
            break
        page.wait_for_timeout(150)
    if order_hit:
        log(f"    {tag} ✅ Big Bang bestätigt die Bestellung nach {time.time() - t_click:.1f}s (Danke-Seite lädt noch)")
        n_done = len(_orders_load().get(code, []))
        mx = int(site.get("max_orders") or 1)
        send(content="@everyone", embed=hook("Successful Checkout! 🎉", GREEN, site.get("name"), url=site.get("url"), fields=[
            ("Total", f"{st['total']:.2f} €", True), ("Menge", str(st["items"][0]["qty"]), True),
            ("Order", f"||{order_hit.get('no')}||" if order_hit.get("no") else "siehe Mail", True),
            ("Payment", "Po predračunu (TRR)", True), ("Mode", "Auto (Button)", True),
            ("Big Bang Bestellung", f"{time.time() - t_click:.1f}s", True),
            ("Bestellungen", f"{n_done}/{'∞' if mx >= 99 else mx}", True), ("Task", site.get("name", "–"), True),
            ("Info", "Zahlungsdaten kommen per Mail – Frist 8 Tage", False)]))
        try:
            page.wait_for_url("**/webshop/hvala/**", timeout=25000)
            log(f"    {tag} 🧾 Danke-Seite erreicht")
        except Exception:  # noqa: BLE001
            try:
                txt = page.inner_text("body")[:3000].lower()
                if "kartic" in txt and "pla" in txt:
                    log(f"    {tag} ⚠️ Big Bang zeigt nach der Bestellung die KARTEN-Zahlungsseite – Bestellung im Konto prüfen (Zahlungsart!)")
                    send(content="@everyone", embed=hook("Zahlungsart prüfen ⚠️", YELLOW, site.get("name"), fields=[
                        ("Status", "Bestellung angelegt, aber Big Bang zeigt die Kartenzahlung statt Vorkasse", False),
                        ("Aktion", "Im Konto/Mail prüfen – nichts eingeben", False)]))
            except Exception:  # noqa: BLE001
                pass
        try:
            page.remove_listener("request", _cap_req)
            page.remove_listener("response", _cap_res)
        except Exception:  # noqa: BLE001
            pass
        return "ordered", f"bestellt (Nr. {order_hit.get('no') or '?'})"
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
        page.wait_for_timeout(1000)
    except Exception:  # noqa: BLE001
        pass
    try:
        page.remove_listener("request", _cap_req)
        page.remove_listener("response", _cap_res)
        dbg = BASE / "cart-debug"
        dbg.mkdir(exist_ok=True)
        (dbg / f"submit-requests-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(
            _json.dumps(captured, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"    {tag} 📝 {len(captured)} Anfragen beim Abschicken mitgeschrieben (cart-debug/submit-requests-…json)")
    except Exception:  # noqa: BLE001
        pass
    body = page.inner_text("body")
    path = page.url.replace(BB_HOME, "/")
    m = re.search(r"(?:naro[čc]il[aou]?|order)[^0-9]{0,40}(\d{6,9})", body, re.I)
    order_no = m.group(1) if m else None
    success = "pregled-narocila" not in page.url and (order_no or re.search(r"hvala|uspe[šs]no|zaklju[čc]en", body, re.I))
    if success:
        log(f"    {tag} ✅ Bestellung abgeschickt nach {time.time() - t0:.1f}s (Seite {path}, Nr. …{(order_no or '???')[-3:]})")
        send(content="@everyone", embed=hook("Successful Checkout! 🎉", GREEN, site.get("name"), url=site.get("url"), fields=[
            ("Total", f"{st['total']:.2f} €", True), ("Menge", str(st["items"][0]["qty"]), True),
            ("Payment", "Po predračunu (TRR)", True),
            ("Order", f"||{order_no}||" if order_no else "siehe Mail", True), ("Mode", "Auto", True),
            ("Info", "Zahlungsdaten kommen per Mail – Frist 8 Tage", False)]))
        return "ordered", f"bestellt (Nr. {order_no or '?'})"
    if "pregled-narocila" in page.url and not _retry:
        # Noch auf der Übersicht → es wurde NICHTS bestellt. Mengen-/Bestandsfehler? Dann mit 1 Stück erneut.
        err = page.evaluate("""() => [...document.querySelectorAll('[class*=error], [class*=Error], [class*=alert], [class*=warning], .invalid-feedback')]
                                     .map(e => e.innerText.trim()).filter(Boolean).join(' | ').slice(0, 300)""")
        if re.search(r"koli[čc]in|zalog|omejit|maks|najve[čc]|quantity|stock", err or "", re.I) and st["items"][0]["qty"] > 1:
            log(f"    {tag} ↩️ Mengenlimit beim Abschicken erkannt ('{err[:80]}') – nichts bestellt, reduziere auf 1 Stück")
            _order_unmark(code)
            try:
                page.evaluate(BB_DROP_ITEM_JS, code)
                cfg = dict(site.get("billing") or _load_billing())
                cfg["shipping_id"] = str(site.get("shipping_id") or cfg.get("shipping_id") or "9")
                r2 = page.evaluate(BB_FAST_JS, [code, None, cfg, True, 1, str(site.get("payment_id") or BB_PAYMENT_ID), []])
                log(f"    {tag} ↩️ neu im Warenkorb mit 1 Stück: {r2.get('why')}")
                page.goto(BB_HOME + "webshop/pregled-narocila/", wait_until="commit", timeout=30000)
                _bb_open_overview(page)
                _bb_ensure_payment_on_overview(page, log, site.get("payment_id"))
                return _bb_submit_order(page, dict(site, qty=1), code, log, send, _retry=True)
            except Exception as e:  # noqa: BLE001
                log(f"    {tag} ↩️ Reduzieren fehlgeschlagen: {str(e).splitlines()[0][:100]}")
    log(f"    {tag} ⚠️ Nach dem Klick keine Bestätigung erkannt (Seite {path}) – NICHT nochmal klicken")
    _bb_debug_dump(page, "submit-unclear", log)
    send(content="@everyone", embed=hook("Checkout unklar", YELLOW, site.get("name"), fields=[
        ("Status", "'Oddaj naročilo' geklickt, keine Bestätigung erkannt", False),
        ("Aktion", "Mails/Konto prüfen – NICHT nochmal bestellen", False)]))
    return "unclear", "Klick erfolgt, Ergebnis unklar"


def _bb_fast_checkout(page, site, log, send, view=None):
    """Big Bang in einem Rutsch: carten + Rechnung + Post per Schnittstelle, Ping SOFORT, dann Übersicht laden."""
    url = site["url"]
    code = str(site.get("code") or "")
    if not code:
        m = re.search(r"izdelek-(\d+)", url)
        code = m.group(1) if m else ""
    scc = site.get("shopping_cart_code")
    cfg = dict(site.get("billing") or _load_billing())
    cfg["shipping_id"] = str(site.get("shipping_id") or cfg.get("shipping_id") or "9")
    pid = str(site.get("payment_id") or BB_PAYMENT_ID)
    ship_txt = "po pošti" if cfg["shipping_id"] == "9" else "prevzem"
    t0 = time.time()
    if not page.url.startswith(BB_HOME):
        page.goto(BB_HOME, wait_until="domcontentloaded", timeout=30000)
    if not code and site.get("bb_id"):   # Quicktask mit Produkt-ID → Artikelnummer nachschlagen
        hit = page.evaluate(BB_ID_LOOKUP_JS, site["bb_id"])
        if not hit:
            return {"ok": False, "detail": f"Produkt-ID {site['bb_id']} bei Big Bang nicht gefunden (offline?)"}
        code, scc = str(hit["code"]), hit.get("shopping_cart_code")
        remember_product(hit)
        log(f"    [BB-Fast] Produkt-ID {site['bb_id']} → Artikelnummer {code} ({hit.get('title')})")
    res = {}
    retry_until = t0 + float(site.get("retry_s") or 10)   # Quick Checkout: bis zu BB_QUICK_RETRY_S nachfassen
    attempt = -1
    while True:
        attempt += 1
        if attempt >= 6 and time.time() > retry_until:
            break
        try:
            res = page.evaluate(BB_FAST_JS, [code, scc, cfg, True, int(site.get("qty") or 1), pid, list(_bb_carted)])
        except Exception as e:  # noqa: BLE001
            if "context was destroyed" in str(e) or "navigation" in str(e):
                page.wait_for_timeout(800)
                continue
            raise
        if attempt < 6 or attempt % 20 == 0 or res.get("added"):
            log(f"    [BB-Fast +{time.time() - t0:4.1f}s] Versuch {attempt + 1}: {res}")
        if res.get("added"):
            break
        page.wait_for_timeout(1500)
    if not res.get("added"):
        return {"ok": False, "detail": f"Big Bang lehnt ab: {res.get('why')}"}
    if site.get("exclusive") and site.get("cart_group"):   # Spalte 'gruppe': erstes gecartetes Produkt sperrt die anderen
        _group_done.add(site["cart_group"])
        log(f"    [Gruppe] {site['cart_group']}: {code} gecartet – andere Produkte dieser Gruppe werden nicht mehr gecartet")
    detail = f"im Warenkorb (Menge {res.get('qty')} von max. {res.get('want', 1)}, Shop-Bestand {res.get('avail')})"
    if res.get("customer_ok") and res.get("shipping_ok"):
        if res.get("scc"):
            _bb_carted.append(res["scc"])
        if res.get("pay_ok"):
            pay_ok = True
            log(f"    [BB-Zahlung +{time.time() - t0:3.1f}s] Aktion: API POST /hapi/latest/customer/ payment={pid} "
                f"({PAY_NAMES.get(pid, pid)}) im Schnellweg → success_saved → ✅")
        else:
            pay_ok = _bb_set_payment(page, log, pid)   # Fallback: einzeln setzen + prüfen
        t_ready = time.time() - t0
        who_clicks = ("🤖 Bot klickt gleich **'Oddaj naročilo'** automatisch." if _bb_will_submit(site, code)
                      else "🖥️ Das **Cart-Fenster am Mac** öffnet gerade die Bestellübersicht → **'Oddaj naročilo'** selbst klicken.")
        auto = _bb_will_submit(site, code)
        send(content="@everyone", embed=hook("Checkout Ready 🛒" if not auto else "Checkout Ready – submitting…", BLUE,
                                             site.get("name"), url=url, fields=[
            ("Mode", MODE_TXT.get(_site_mode(site), "Manuell"), True),
            ("Payment", f"{PAY_NAMES.get(pid, pid)} {'✓' if pay_ok else '⚠️'}", True),
            ("Shipping", "Pošta" if cfg["shipping_id"] == "9" else "Osebni prevzem", True),
            ("Task", site.get("name", "–"), True),
            ("Speed", f"{t_ready:.1f}s", True), ("Menge", f"{res.get('qty')} (max. {res.get('want', 1)})", True),
            ("Next", ("Bot schickt die Bestellung jetzt direkt ab (Big Bang braucht ~15 s)" if BB_API_SUBMIT
                      else "Bot klickt 'Oddaj naročilo' automatisch") if auto
             else "Im Cart-Fenster am Mac 'Oddaj naročilo' klicken", False)]))
        if pay_ok and _site_mode(site) == "1" and _bb_will_submit(site, code) and BB_API_SUBMIT:
            log(f"    [BB-Fast +{t_ready:4.1f}s] Ping raus – schicke Bestellung direkt ab")
            st_, msg_ = _bb_api_submit(page, site, code, log, send, view=view, t_start=t0, t_ready=t_ready,
                                       ship=("Pošta" if cfg["shipping_id"] == "9" else "Osebni prevzem"))
            if st_ != "fallback":
                return {"ok": True, "pinged": True, "submit": st_, "detail": detail + f" | {msg_} | {time.time() - t0:.1f}s"}
        log(f"    [BB-Fast +{t_ready:4.1f}s] Ping raus – lade Bestellübersicht")
        if view is not None:   # Übersicht im Tab des Tasks anzeigen (gleiche Session/Warenkorb)
            page = view
        try:
            page.goto(BB_HOME + "webshop/pregled-narocila/", wait_until="commit", timeout=30000)
            _bb_open_overview(page)
            page.bring_to_front()
            body = page.inner_text("body").lower()
            good = (cfg.get("same") or cfg["last_name"].lower() in body) and ship_txt in body
            good = _bb_ensure_payment_on_overview(page, log, pid) and good
            log(f"    [BB-Fast +{time.time() - t0:4.1f}s] Übersicht {'✅ geprüft' if good else '⚠️ Rechnung/Post nicht bestätigt'}")
            if good:
                sub, sub_msg = _bb_submit_order(page, site, code, log, send)
                return {"ok": True, "pinged": True, "submit": sub,
                        "detail": detail + f" | Übersicht nach {time.time() - t0:.1f}s | {sub_msg}"}
        except Exception as e:  # noqa: BLE001
            log(f"    [BB-Fast] Übersicht-Fehler: {str(e).splitlines()[0][:120]}")
        pf_ok, pf_msg = _bb_prefill_checkout(page, log, cfg)
        send(content=("✅ Bestellübersicht steht jetzt (nach Klickweg)." if pf_ok
                      else f"⚠️ Checkout hakt: {pf_msg}"))
        if pf_ok:
            sub, sub_msg = _bb_submit_order(page, site, code, log, send)
            pf_msg += " | " + sub_msg
        return {"ok": True, "pinged": True, "detail": detail + " | " + pf_msg}
    log(f"    [BB-Fast] Rechnung/Versand per Schnittstelle nicht bestätigt ({res.get('why_customer')}) – nehme Klickweg")
    pf_ok, pf_msg = _bb_prefill_checkout(page, log, cfg)
    return {"ok": True, "pinged": False, "prefill_ok": pf_ok, "detail": detail + " | " + pf_msg}


def _bb_prefill_checkout(page, log, cfg=None):
    """Nach dem Carten: Checkout bis zur Bestellübersicht vorausfüllen. Bestellt NICHT – 'Oddaj naročilo' klickst du."""
    import json as _json
    cfg = dict(cfg or _load_billing())
    if cfg.get("same"):   # Profil "konto": Rechnung = Lieferadresse → nichts auszufüllen, nur Post + Übersicht
        cfg.update({"first_name": "", "last_name": "", "address": "", "zipcode": "", "city": "", "country_id": "3"})
    t0 = time.time()

    def step(msg):
        path = page.url.replace(BB_HOME, "/")
        log(f"    [BB-Checkout +{time.time() - t0:4.1f}s] {msg}  (Seite: {path})")

    def goto_checkout(target, wait_sel=None, tries=3):
        """Öffnet eine Checkout-Seite; landet Big Bang woanders (z.B. Login-Umleitung auf /uporabnik/), nochmal."""
        for i in range(tries):
            page.goto(BB_HOME + target, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(400)
            if target.strip("/") in page.url:
                if wait_sel:
                    try:
                        page.wait_for_selector(wait_sel, state="attached", timeout=8000)
                    except Exception:  # noqa: BLE001
                        step(f"Element {wait_sel} noch nicht da (Versuch {i + 1})")
                        continue
                return True
            step(f"umgeleitet statt {target} (Versuch {i + 1}) – öffne erneut")
        return False

    # Schnellweg: Kunden-/Rechnungsdaten + Postversand direkt per Schnittstelle setzen (wie die Seite beim
    # 'Naslednji korak'), dann sofort die Bestellübersicht öffnen. Klappt das nicht → normaler Klickweg.
    try:
        step("Schnellweg: setze Rechnungsdaten + Postversand per Schnittstelle")
        api = page.evaluate("""async (cfg) => {
            const J = async (u, o) => { const r = await fetch(u, Object.assign({credentials: 'include'}, o || {}));
                                        return await r.json().catch(() => ({success: false, http: r.status})); };
            const cart = await J('/hapi/latest/webshop/cart/');
            const cu = (cart.data || {}).customer || {};
            const ad = cu.address || {};
            const body = {
                b_country: cfg.country_id, country: ad.country || '3', email: cu.email, phone: cu.phone,
                first_name: cu.first_name, last_name: cu.last_name, address: ad.street,
                zipcode: ad.zipcode, city: ad.city, location: `${ad.zipcode} ${ad.city}`,
                b_same_as_shipping: false, b_r1: false, b_company_oib: '',
                b_first_name: cfg.first_name, b_last_name: cfg.last_name, b_address: cfg.address,
                b_zipcode: cfg.zipcode, b_city: cfg.city, b_location: `${cfg.zipcode} ${cfg.city}`,
                b_phone: cu.phone, b_company_name: '', b_company_address: '', b_company_zipcode: '', b_company_city: '',
                _change_fields: 'first_name:max_length=20,last_name:max_length=30,b_first_name:max_length=20,b_last_name:max_length=30,phone:type=tel,b_phone:type=tel,b_company_oib:type=tel',
                lang: 'si'};
            const c = await J('/hapi/latest/customer/?type=webshop.customer',
                {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(body)});
            const s = await J('/hapi/latest/webshop/parcel-default-shipping/',
                {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({lang: 'si'})});
            return {customer: c, shipping: s, shipping_address_ok: !!(ad.street && ad.zipcode)};
        }""", cfg)
        step(f"Schnittstelle: Kunde={api.get('customer', {}).get('data')} Versand={api.get('shipping', {}).get('data')}")
        if api.get("customer", {}).get("success") and api.get("shipping_address_ok"):
            page.goto(BB_HOME + "webshop/pregled-narocila/", wait_until="commit", timeout=30000)
            _bb_open_overview(page)
            body = page.inner_text("body").lower()
            ok_name = cfg["last_name"].lower() in body
            ok_post = "po pošti" in body
            step(f"Übersicht geladen – Rechnung {cfg['last_name']}: {ok_name}, Post-Versand: {ok_post}")
            if "pregled-narocila" in page.url and ok_name and ok_post:
                page.bring_to_front()
                pay = _bb_ensure_payment_on_overview(page, log)
                step(f"✅ Bestellübersicht erreicht (Schnellweg), Zahlung {BB_PAYMENT_NAME}: {pay} – wartet auf dich ('Oddaj naročilo')")
                return True, f"Checkout vorausgefüllt – im Cart-Fenster nur noch 'Oddaj naročilo' klicken (Zahlung: {BB_PAYMENT_NAME}{'' if pay else ' – PRÜFEN'})"
        step("Schnellweg nicht bestätigt – nehme Klickweg")
    except Exception as e:  # noqa: BLE001
        step(f"Schnellweg-Fehler ({str(e).splitlines()[0][:100]}) – nehme Klickweg")

    stage = "Kundendaten öffnen"
    try:
        step("Klickweg – öffne Kundendaten")
        if not goto_checkout("webshop/kupec/", 'input[name="b_same_as_shipping_extra"]'):
            raise RuntimeError("Kundendaten-Seite lädt nicht (Umleitung/Login?)")
        step("Kundendaten geladen")

        stage = "Haken 'Rechnung = Lieferadresse' entfernen"
        if page.evaluate("() => document.querySelector('input[name=\"b_same_as_shipping_extra\"]').checked"):
            page.evaluate("() => document.querySelector('input[name=\"b_same_as_shipping_extra\"]').click()")
            page.wait_for_timeout(700)
        step("Rechnungsformular offen")

        stage = "Rechnung auf Privatperson"
        page.evaluate("() => { const r = document.querySelector('input[name=\"billing_type\"]'); if (r && !r.checked) r.click(); }")

        stage = "Rechnungsland"
        if not page.query_selector('select[name="b_country"]'):
            page.get_by_text("Spremeni", exact=True).first.click()
            page.wait_for_selector('select[name="b_country"]', timeout=5000)
        page.select_option('select[name="b_country"]', cfg["country_id"])
        page.wait_for_timeout(900)
        step(f"Land gesetzt (id {cfg['country_id']})")

        stage = "Rechnungsadresse eintragen"
        page.fill('input[name="b_first_name"]', cfg["first_name"])
        page.fill('input[name="b_last_name"]', cfg["last_name"])
        page.fill('input[name="b_address"]', cfg["address"])
        if page.is_visible('input[name="b_zipcode"]'):
            page.fill('input[name="b_zipcode"]', cfg["zipcode"])
            page.fill('input[name="b_city"]', cfg["city"])
        else:
            page.fill('input[name="b_location"]', f'{cfg["zipcode"]} {cfg["city"]}')
        page.wait_for_timeout(500)
        step("Rechnungsadresse eingetragen")

        stage = "Weiter zur Versandart"
        page.get_by_role("button", name="Naslednji korak").first.click()
        try:
            page.wait_for_url("**/webshop/dostava/**", timeout=15000)
        except Exception:  # noqa: BLE001
            err = page.evaluate("() => [...document.querySelectorAll('[class*=error], .invalid-feedback, [class*=Error]')].map(e => e.innerText.trim()).filter(Boolean).slice(0, 5)")
            raise RuntimeError(f"Weiter zu Versand klappt nicht – Fehlermeldungen auf der Seite: {err}")
        page.wait_for_timeout(1200)
        step("Versandseite geladen")

        stage = "Versand per Post"
        picked = page.evaluate("""(v) => { const r = [...document.querySelectorAll('input[type=radio]')].find(i => i.value === v);
                                 if (!r) return 'nicht gefunden'; if (!r.checked) (r.closest('label') || r).click(); return 'ok'; }""",
                               cfg.get("shipping", "dostavna_sluzba"))
        page.wait_for_timeout(900)
        step(f"Post-Versand: {picked}")

        stage = "Weiter zur Übersicht"
        page.get_by_role("button", name="Naslednji korak").first.click()
        page.wait_for_url("**/webshop/pregled-narocila/**", timeout=15000)
        page.wait_for_timeout(800)
        page.bring_to_front()
        stage = "Zahlungsart"
        pay = _bb_ensure_payment_on_overview(page, log)
        step(f"✅ Bestellübersicht erreicht, Zahlung {BB_PAYMENT_NAME}: {pay} – wartet auf dich ('Oddaj naročilo')")
        return True, f"Checkout vorausgefüllt – im Cart-Fenster nur noch 'Oddaj naročilo' klicken (Zahlung: {BB_PAYMENT_NAME}{'' if pay else ' – PRÜFEN'})"
    except Exception as e:  # noqa: BLE001
        step(f"❌ hängt bei '{stage}': {str(e).splitlines()[0][:160]}")
        try:
            page.bring_to_front()
            dbg = BASE / "cart-debug"
            dbg.mkdir(exist_ok=True)
            stamp = time.strftime('%Y%m%d-%H%M%S')
            page.screenshot(path=str(dbg / f"bb-checkout-{stamp}.png"), full_page=True)
            (dbg / f"bb-checkout-{stamp}.html").write_text(page.content(), encoding="utf-8")
            step(f"Screenshot: cart-debug/bb-checkout-{stamp}.png")
        except Exception:  # noqa: BLE001
            pass
        return False, f"Checkout-Vorausfüllen hängt bei '{stage}' – im Cart-Fenster selbst weitermachen"


def _bb_precart_setup(page, log):
    """Precart-Tasks: Produkt in Menge X in den Warenkorb legen (geht auch ausverkauft) und merken."""
    for code, site in TASK_SITES.items():
        if not site.get("precart") or site.get("mode") not in ("1", "dry"):
            continue
        if len(_orders_load().get(code, [])) >= int(site.get("max_orders") or 1):
            log(f"  📌 Precart {site['name']}: Bestell-Limit schon erreicht – nicht in den Warenkorb")
            continue
        try:
            r = page.evaluate(BB_PRECART_ADD_JS, [code, int(site.get("qty") or 1)])
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "why": str(e).splitlines()[0][:80]}
        PRECART[code] = {"site": site, "status": "waiting", "scc": r.get("scc"), "last_add": time.time()}
        log(f"  📌 Precart {site['name']}: " + (f"{site.get('qty', 1)}× im Warenkorb – überwache Warenkorb alle {BB_PRECART_POLL:.1f}s"
                                                if r.get("ok") else f"in den Warenkorb fehlgeschlagen ({r.get('why')})"))


def _bb_precart_poll(page, log, force=False):
    """Warenkorb prüfen: Precart-Artikel ohne Fehler = kaufbar → Checkout-Job starten."""
    if not PRECART or (not force and time.time() - _precart_last[0] < BB_PRECART_POLL):
        return
    _precart_last[0] = time.time()
    try:
        r = page.evaluate(BB_PRECART_POLL_JS)
    except Exception:  # noqa: BLE001
        return
    if not r:
        return
    items = {i["code"]: i for i in r.get("items", [])}
    for code, st in PRECART.items():
        if st["status"] != "waiting":
            continue
        site = st["site"]
        it = items.get(code)
        if not it:   # verschwunden (z.B. nach Bestellung eines anderen Tasks) → wieder rein
            if time.time() - st.get("last_add", 0) > 20:
                st["last_add"] = time.time()
                try:
                    a = page.evaluate(BB_PRECART_ADD_JS, [code, int(site.get("qty") or 1)])
                    st["scc"] = a.get("scc") or st.get("scc")
                    log(f"  📌 Precart {site['name']}: wieder in den Warenkorb gelegt ({a.get('why')})")
                except Exception:  # noqa: BLE001
                    pass
            continue
        st["scc"] = it.get("scc") or st.get("scc")
        errs = it.get("errors") or []
        part = [e for e in errs if e.get("label") == "error_no_available_qty" and (e.get("qty") or 0) > 0]
        if part and not [e for e in errs if e not in part]:   # nur teilweise verfügbar → Menge anpassen
            q = min(int(part[0]["qty"]), int(site.get("qty") or 1))
            if q != it["qty"]:
                log(f"  📌 Precart {site['name']}: nur {part[0]['qty']} verfügbar – setze Menge auf {q}")
                try:
                    page.evaluate(BB_PRECART_ADD_JS, [code, q])
                except Exception:  # noqa: BLE001
                    pass
                continue
        if not errs:
            st["status"] = "triggered"
            log(f"  📌 Precart {site['name']}: im Warenkorb jetzt KAUFBAR ({it['qty']} Stück) – checke aus")
            job = dict(site)
            job.update({"precart_go": True, "precart_scc": st["scc"], "cart_group": f"precart-{code}"})
            _q.put(job)


def _bb_precart_checkout(page, site, log, send, view=None):
    """Checkout für einen Precart-Artikel, der schon im Warenkorb liegt (weniger Schritte)."""
    t0 = time.time()
    code = str(site.get("code"))
    st = PRECART.get(code, {})
    cfg = dict(site.get("billing") or _load_billing())
    cfg["shipping_id"] = str(site.get("shipping_id") or cfg.get("shipping_id") or "9")
    pid = str(site.get("payment_id") or BB_PAYMENT_ID)
    scc = site.get("precart_scc") or st.get("scc")
    res = page.evaluate(BB_FAST_JS, [code, scc, cfg, 2, int(site.get("qty") or 1), pid, [scc] if scc else []])
    t_ready = time.time() - t0
    log(f"    [BB-Precart +{t_ready:4.1f}s] Rechnung/Versand/Zahlung: {res}")
    ok = res.get("customer_ok") and res.get("shipping_ok")
    mode = _site_mode(site)
    result, msg = "failed", "Rechnung/Versand nicht gesetzt"
    if ok:
        if res.get("pay_ok"):
            log(f"    [BB-Zahlung +{t_ready:3.1f}s] Aktion: API POST /hapi/latest/customer/ payment={pid} "
                f"({PAY_NAMES.get(pid, pid)}) im Schnellweg → success_saved → ✅")
        else:
            _bb_set_payment(page, log, pid)
        ship = "Pošta" if cfg["shipping_id"] == "9" else "Osebni prevzem"
        send(content="@everyone", embed=hook("Precart: Checkout Ready 🛒" + (" – submitting…" if mode == "1" else ""), BLUE,
                                             site.get("name"), url=site.get("url"), fields=[
            ("Mode", MODE_TXT.get(mode, mode), True), ("Payment", PAY_NAMES.get(pid, pid), True), ("Shipping", ship, True),
            ("Speed", f"{t_ready:.1f}s", True), ("Task", site.get("name", "–"), True),
            ("Next", "Bot schickt die Bestellung direkt ab" if mode == "1" else "Dry-Run – bestellt nicht", False)]))
        if mode == "1":
            result, msg = _bb_api_submit(page, site, code, log, send, view=view, t_start=t0, t_ready=t_ready, ship=ship)
            if result == "fallback":   # über die Übersicht + Button
                tgt = view or page
                try:
                    _bb_open_overview(tgt)
                    _bb_ensure_payment_on_overview(tgt, log, pid)
                    result, msg = _bb_submit_order(tgt, site, code, log, send)
                except Exception as e:  # noqa: BLE001
                    result, msg = "failed", str(e).splitlines()[0][:100]
        else:
            chk = page.evaluate(BB_ORDER_JS, [code, int(site.get("qty") or 1), float(site.get("max_total") or BB_MAX_TOTAL), pid, False])
            log(f"    [BB-Bestellung] Prüfung (Schnittstelle): " + ", ".join(f"{'✅' if v else '❌'} {k}" for k, v in (chk.get("checks") or {}).items())
                + f" | {chk.get('total', 0):.2f} €")
            log(f"    [BB-Bestellung] 🧪 DRY-RUN: alles grün – WÜRDE jetzt bestellen ({chk.get('total', 0):.2f} €). Bestellt NICHT."
                if chk.get("ok") else "    [BB-Bestellung] ⛔ DRY: Prüfung nicht grün")
            result, msg = ("dry", "Dry-Run ok") if chk.get("ok") else ("blocked", "Prüfung nicht grün")
    # Zustand: nochmal (Bestellungen > 1) oder fertig
    n_ = len(_orders_load().get(code, []))
    mx = int(site.get("max_orders") or 1)
    if result == "ordered" and n_ < mx:
        st["status"] = "waiting"
        st["last_add"] = 0   # beim nächsten Durchlauf wieder in den Warenkorb
        log(f"  🔁 {site['name']}: Bestellung {n_}/{'∞' if mx >= 99 else mx} – Precart geht weiter")
    elif result in ("ordered", "dry", "blocked"):
        st["status"] = "done"
    else:
        st["status"] = "waiting"
    return {"ok": result in ("ordered", "dry"), "pinged": ok, "submit": result,
            "detail": f"Precart | {msg} | {time.time() - t0:.1f}s"}


def _bb_warmup(ctx, page, log):
    """Probelauf vor dem Drop: Warm-up-Produkt carten → Rechnung/Versand/Zahlung → Bestellübersicht laden
    (in einem Extra-Tab) → wieder aus dem Warenkorb nehmen. Bestellt NIE. Danach ist alles vorgeladen."""
    t0 = time.time()
    tmp = None
    log(f"  🔥 Warm-up-Run startet (Produkt {BB_WARMUP_PRODUCT}) …")
    try:
        tmp = ctx.new_page()
        site = {"name": "WARM-UP", "url": f"{BB_HOME}izdelek-{BB_WARMUP_PRODUCT}/", "code": BB_WARMUP_PRODUCT,
                "mode": "0", "qty": 1, "billing": DEFAULT_SITE.get("billing"),
                "payment_id": DEFAULT_SITE.get("payment_id"), "shipping_id": DEFAULT_SITE.get("shipping_id")}
        r = _bb_fast_checkout(page, site, log, lambda **k: None, view=tmp)
        ok = r.get("ok") and r.get("pinged") and "hängt" not in str(r.get("detail", ""))
        if not ok:   # meist: Sitzung abgelaufen → frische Seite zeigt leeren Warenkorb + 'Prijavi se'
            page.evaluate(BB_CLEAR_JS)
            _bb_carted.clear()
            tmp.goto(BB_HOME, wait_until="domcontentloaded", timeout=30000)
            if not _bb_logged_in(tmp):
                log("  🔥 Warm-up: Cart-Fenster ist ausgeloggt (Sitzung abgelaufen) – logge neu ein …")
                _last_autologin[0] = 0.0
                if _bb_auto_login(page, log):
                    page.goto(BB_HOME, wait_until="domcontentloaded", timeout=30000)
                    log("  🔥 Warm-up: zweiter Versuch nach Login …")
                    r = _bb_fast_checkout(page, site, log, lambda **k: None, view=tmp)
                    ok = r.get("ok") and r.get("pinged") and "hängt" not in str(r.get("detail", ""))
                elif _bb_require_login(page, log, "Warm-up/Precart", _notify_ref[0]):
                    page.goto(BB_HOME, wait_until="domcontentloaded", timeout=30000)
                    log("  🔥 Warm-up: zweiter Versuch nach Login …")
                    r = _bb_fast_checkout(page, site, log, lambda **k: None, view=tmp)
                    ok = r.get("ok") and r.get("pinged") and "hängt" not in str(r.get("detail", ""))
        cr = page.evaluate(BB_CLEAR_JS)
        _bb_carted.clear()
        left = cr.get("left")
        log(f"  🔥 Warm-up-Run {'✅ OK' if ok else '⚠️ unvollständig'} in {time.time() - t0:.1f}s – {r.get('detail', '')[:90]}"
            + (" – Warenkorb wieder leer" if not left else f" – ⚠️ {left} Artikel noch im Warenkorb!"))
        try:   # Kundendaten-Zwischenspeicher im Haupt-Tab auffrischen
            page.evaluate(BB_FAST_JS, ["", None, _load_billing(), False, 1, None, []])
        except Exception:  # noqa: BLE001
            pass
        return ok
    except Exception as e:  # noqa: BLE001
        log(f"  🔥 Warm-up-Run Fehler: {str(e).splitlines()[0][:120]}")
        try:
            page.evaluate(BB_CLEAR_JS)
            _bb_carted.clear()
        except Exception:  # noqa: BLE001
            pass
        return False
    finally:
        if tmp is not None:
            try:
                tmp.close()
            except Exception:  # noqa: BLE001
                pass


def _open_in_normal_chrome(url):
    import subprocess, sys as _sys
    if _sys.platform != "darwin":
        return
    try:
        subprocess.Popen(["open", "-a", "Google Chrome", url])
    except Exception:  # noqa: BLE001
        pass


def _warm(page, home, kind):
    page.goto(home, wait_until="domcontentloaded", timeout=45000)
    passed = _pass_challenge(page, None, max_s=30)
    if not passed:
        return "cf"
    logged = _logged_in(page) if kind == "mimovrste" else _bb_logged_in(page)
    if kind == "bigbang" and logged and not _bb_right_account(page, _log_ref[0]):
        logged = False
        page.goto(home, wait_until="domcontentloaded", timeout=45000)
    if kind == "bigbang" and not logged and _bb_auto_login(page, _log_ref[0]):
        logged = True
    if kind == "bigbang" and logged:
        try:   # Rechnungsdaten aus dem Profil schon vorab hinterlegen → beim Drop ein Schritt weniger
            page.evaluate(BB_FAST_JS, ["", None, _load_billing(), False, 1, None, []])
        except Exception:  # noqa: BLE001
            pass
    if logged is None:
        return "ok"  # Prüfung kurz nicht möglich (Seite lud) – kein Fehlalarm
    return "ok" if logged else "logout"


def _worker(log, discord_sync, headless):
    _log_ref[0] = log
    def discord(**kw):   # Discord-Pings im Hintergrund senden – blockiert den Checkout nicht
        threading.Thread(target=discord_sync, kwargs=kw, daemon=True).start()
    _notify_ref[0] = discord
    pw = _sync_playwright()().start()
    ctx = _launch(pw, headless)
    _lighten(ctx, log)
    homes_all = {"mimovrste": "https://www.mimovrste.com/", "bigbang": BB_HOME}
    homes = {k: v for k, v in homes_all.items() if k in SHOPS}
    pages = {}
    for i, kind in enumerate(homes):
        pages[kind] = (ctx.pages[0] if (i == 0 and ctx.pages) else ctx.new_page())
    states = {}

    def report(kind, st):
        if states.get(kind) == st:
            return
        states[kind] = st
        if st == "ok":
            log(f"  🛒 Auto-Cart {kind}: bereit (eingeloggt, Cloudflare ok)")
        elif st == "cf":
            log(f"  ⚠️ Auto-Cart {kind}: Cloudflare-Prüfung im Cart-Fenster offen")
            discord(content=f"⚠️ Auto-Cart {kind}: Cloudflare-Prüfung im Cart-Fenster – bitte kurz bestätigen.")
        elif st == "logout":
            log(f"  ⚠️ Auto-Cart {kind}: NICHT eingeloggt – `monitor.py --cart-login` ausführen")
            discord(content=f"⚠️ Auto-Cart {kind}: nicht eingeloggt – bitte `monitor.py --cart-login` ausführen.")
        else:
            log(f"  ⚠️ Auto-Cart {kind}: Fehler beim Aufwärmen")

    # Start: beide Shops öffnen, Login prüfen; fehlt einer, wartet der Worker, bis du dich IM SELBEN FENSTER
    # eingeloggt und im Terminal Enter gedrückt hast. Das Fenster bleibt danach offen und cartet.
    while True:
        for kind in pages:
            try:
                _status[kind] = _warm(pages[kind], homes[kind], kind)
            except Exception as e:  # noqa: BLE001
                _status[kind] = "err"
                log(f"  Auto-Cart {kind} Start-Fehler: {e}")
        _status_ready.set()
        if all(v == "ok" for v in _status.values()):
            break
        _login_done.wait()
        _login_done.clear()
        _status_ready.clear()
        if _status.get("_skip"):
            break
    for kind in pages:
        report(kind, _status.get(kind, "err"))
    if "bigbang" in pages and BB_CLEAR_CART:   # vor dem ersten Task: Warenkorb leer machen
        try:
            cr = pages["bigbang"].evaluate(BB_CLEAR_JS)
            _bb_carted.clear()
            if cr.get("removed"):
                log(f"  🧹 Warenkorb beim Start geleert ({cr['removed']} Artikel" + (", ⚠️ Rest noch drin)" if cr.get("left") else ")"))
            else:
                log("  🧹 Warenkorb ist leer")
        except Exception as e:  # noqa: BLE001
            log(f"  🧹 Warenkorb leeren fehlgeschlagen: {str(e).splitlines()[0][:80]}")
    if "bigbang" in pages and TASK_TABS:
        _bb_require_login(pages["bigbang"], log, "Start", discord)
    if "bigbang" in pages and BB_WARMUP and TASK_TABS:
        _bb_warmup(ctx, pages["bigbang"], log)
    if "bigbang" in pages and any(s_.get("precart") for s_ in TASK_SITES.values()):
        _bb_precart_setup(pages["bigbang"], log)
    task_pages = {}
    if "bigbang" in pages:
        for tname, turl in TASK_TABS:   # pro Task ein eigener Tab (gleiche Session → gleicher Warenkorb)
            try:
                tp = ctx.new_page()
                tp.goto(turl, wait_until="commit", timeout=15000)   # nicht auf vollständiges Laden warten
                task_pages[tname] = tp
                log(f"  🗂️ Tab für Task '{tname}' geöffnet")
            except Exception as e:  # noqa: BLE001
                log(f"  🗂️ Tab für Task '{tname}' konnte nicht geöffnet werden: {str(e).splitlines()[0][:80]}")
    list(pages.values())[0].bring_to_front()

    last_warm = time.time()
    while True:
        try:
            site = _q.get(timeout=(0.5 if PRECART else 2))
        except queue.Empty:
            if PRECART and "bigbang" in pages:
                _bb_precart_poll(pages["bigbang"], log)
            # gespeicherte Task-Datei: Tasks, die jetzt öfter bestellen dürfen, sofort nochmal starten
            before = _task_mtime[0]
            _refresh_tasks(log)
            if before and _task_mtime[0] != before:
                done_all = _orders_load()
                for c_, ts in list(TASK_SITES.items()):
                    n_ = len(done_all.get(c_, []))
                    if 1 <= n_ < int(ts.get("max_orders") or 1) and ts.get("mode") == "1":
                        log(f"  🔁 {ts['name']}: jetzt bis {ts.get('max_orders')} Bestellungen erlaubt ({n_} erledigt) – starte nächste Runde")
                        _q.put(ts)
            if time.time() - last_warm >= 120:
                last_warm = time.time()
                for kind in pages:
                    try:
                        st_ = _warm(pages[kind], homes[kind], kind)
                        report(kind, st_)
                        if kind == "bigbang" and st_ == "logout" and TASK_TABS:
                            if _bb_require_login(pages[kind], log, "Precart/Checkout", discord):
                                report(kind, "ok")
                    except Exception:  # noqa: BLE001
                        report(kind, "err")
            continue
        if "__cleanup__" in site:
            try:
                res = pages["bigbang"].evaluate("""async (code) => {
                    const p = await (await fetch('/api/nuxtapi/catalog/products/', {method: 'POST', credentials: 'include',
                        headers: {'content-type': 'application/json'}, body: JSON.stringify({code: [code], only_available: false,
                        limit: 5, response_fields: ['code', 'shopping_cart_code']})})).json();
                    const hit = ((p.data || {}).items || []).find(i => String(i.code) === code);
                    if (!hit) return 'nicht gefunden';
                    const r = await fetch('/hapi/latest/webshop/product/', {method: 'DELETE', credentials: 'include',
                        headers: {'content-type': 'application/json'}, body: JSON.stringify([{shopping_cart_code: hit.shopping_cart_code}])});
                    return (await r.text()).slice(0, 120);
                }""", re.search(r"izdelek-(\d+)", site["__cleanup__"]).group(1))
                log(f"  🧹 Testartikel entfernt: {res}")
            except Exception as e:  # noqa: BLE001
                log(f"  🧹 Entfernen fehlgeschlagen ({e}) – bitte im Fenster selbst rausnehmen")
            continue
        t0 = time.time()
        _refresh_tasks(log)
        fresh = TASK_SITES.get(str(site.get("code") or ""))
        if fresh is not None and fresh is not site and not site.get("force_submit"):
            for k in ("qty", "max_total", "max_orders", "mode", "payment_id", "shipping_id", "billing", "profile"):
                if k in fresh:
                    site[k] = fresh[k]
        url, name = site["url"], site["name"]
        log(f"  ▶ Task-Start: {name}")
        kind = "bigbang" if "bigbang.si" in url else "mimovrste"
        try:
            if kind == "bigbang":
                tp = task_pages.get(site.get("name"))
                if tp is not None and tp.is_closed():
                    tp = None
                code_ = str(site.get("code") or "")
                if site.get("precart") and not site.get("precart_go") and code_ in PRECART:
                    # Precart-Task: Monitor meldet Restock → sofort im Warenkorb nachsehen statt neu zu carten
                    log(f"  📌 Precart {name}: Monitor meldet Restock – prüfe Warenkorb sofort")
                    _bb_precart_poll(pages[kind], log, force=True)
                    continue
                removed = []
                if PRECART:   # andere (Precart-)Artikel kurz raus, damit nur dieses Produkt bestellt wird
                    try:
                        removed = pages[kind].evaluate(BB_REMOVE_OTHERS_JS, code_)
                        if removed:
                            log(f"  📌 {len(removed)} andere Precart-Artikel kurz aus dem Warenkorb genommen")
                    except Exception:  # noqa: BLE001
                        removed = []
                try:
                    if site.get("precart_go"):
                        r = _bb_precart_checkout(pages[kind], site, log, discord, view=tp)
                    else:
                        # Schnittstellen-Aufrufe im vorgewärmten Haupt-Tab (schnell), Übersicht danach im Task-Tab
                        r = _bb_fast_checkout(pages[kind], site, log, discord, view=tp)
                finally:
                    for it_ in removed:   # danach wieder rein
                        try:
                            pages[kind].evaluate(BB_PRECART_ADD_JS, [it_["code"], it_["qty"]])
                        except Exception:  # noqa: BLE001
                            pass
                    if removed:
                        log(f"  📌 {len(removed)} Precart-Artikel wieder im Warenkorb")
                    if site.get("precart_go") and PRECART.get(code_, {}).get("status") == "waiting":
                        try:   # nochmal bestellen erlaubt → Produkt wieder in den Warenkorb
                            pages[kind].evaluate(BB_PRECART_ADD_JS, [code_, int(site.get("qty") or 1)])
                            PRECART[code_]["last_add"] = time.time()
                        except Exception:  # noqa: BLE001
                            pass
                ok, clicked, detail, reserved, shot, cart_url = r["ok"], r["ok"], r["detail"], None, None, BB_CART_URL
                pf_ok = r.get("prefill_ok", True)
                if not ok and site.get("precart_go"):
                    log(f"  📌 Precart {name}: {detail}")
                    continue
                if not ok:
                    _open_in_normal_chrome(url)   # Plan B
                elif r.get("pinged"):
                    log(f"  ✅ Big Bang fertig: {name} ({time.time() - t0:.1f}s, {detail})")
                    if r.get("submit") == "ordered" and not site.get("precart_go"):   # Task darf mehrfach bestellen? Dann sofort nochmal
                        c_ = str(site.get("code") or "")
                        _refresh_tasks(log)
                        mx = int((TASK_SITES.get(c_) or site).get("max_orders") or 1)
                        n_ = len(_orders_load().get(c_, []))
                        if c_ and n_ < mx:
                            log(f"  🔁 {name}: Bestellung {n_}/{mx} – starte nächste Runde")
                            _q.put(site)
                    continue
            else:
                pf_ok = None
                ok, clicked, detail, reserved, shot, cart_url = _cart_mimovrste(pages[kind], site, log)
        except Exception as e:  # noqa: BLE001
            pf_ok = None
            ok, clicked, detail, reserved, shot, cart_url = False, False, str(e).splitlines()[0][:150], None, None, homes[kind]
        dt = time.time() - t0
        if ok and kind == "bigbang" and not pf_ok:
            log(f"  🛒 Big Bang im Warenkorb, Checkout NICHT vorausgefüllt: {name} ({dt:.1f}s, {detail})")
            discord(content="@everyone", embed=hook("Carted – Checkout manuell", YELLOW, name, url=url, fields=[
                ("Status", detail, False), ("Speed", f"{dt:.1f}s", True),
                ("Next", "Checkout im Cart-Fenster am Mac selbst abschließen", False)]))
            continue
        if ok and kind == "bigbang":
            log(f"  ✅ Big Bang bereit zum Bezahlen: {name} ({dt:.1f}s, {detail})")
            discord(content="@everyone", embed=hook("Checkout Ready 🛒", BLUE, name, url=url, fields=[
                ("Payment", BB_PAYMENT_NAME, True), ("Shipping", "Pošta", True), ("Speed", f"{dt:.1f}s", True),
                ("Next", "Im Cart-Fenster am Mac 'Oddaj naročilo' klicken", False)]))
            continue
        if ok:
            res_txt = f"noch {reserved} Min" if reserved else ("ca. 20 Min" if kind == "mimovrste" else "im Cart-Fenster am Mac – sofort")
            log(f"  🛒 IN DEN WARENKORB gelegt: {name} ({dt:.1f}s, {detail}, {res_txt})")
            discord(content="@everyone", embed=hook("Carted! 🛒", GREEN, name, url=cart_url, site=kind, fields=[
                ("Reserviert", res_txt, True), ("Speed", f"{dt:.1f}s", True),
                ("Next", f"Jetzt auschecken: {cart_url}", False)]))
        elif clicked:
            log(f"  ⚠️ Auto-Cart: {name} geklickt, Bestätigung unklar – {detail}")
            discord(content="@everyone", embed=hook("Cart unklar", YELLOW, name, url=url, fields=[
                ("Status", detail, False), ("Next", f"Warenkorb sofort prüfen: {cart_url}", False)]))
        else:
            log(f"  ❌ Auto-Cart fehlgeschlagen: {name} – {detail}" + (f" (Screenshot: {shot})" if shot else ""))
            discord(content="@everyone", embed=hook("Checkout Failed", RED_C, name, url=url, fields=[
                ("Grund", detail, False), ("Next", "Schnell manuell carten", False)]))


def start(log, discord, headless=True):
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_worker, args=(log, discord, headless), daemon=True, name="autocart").start()


def wait_until_logged_in():
    """Läuft im Haupt-Thread: zeigt, welcher Shop nicht eingeloggt ist, und wartet auf dein Enter."""
    while True:
        _status_ready.wait()
        missing = [k for k, v in _status.items() if k != "_skip" and v != "ok"]
        if not missing:
            print(f"✅ Cart-Fenster eingeloggt ({', '.join(sorted(SHOPS))}) – Monitor startet.\n", flush=True)
            _start_stdin_reader()
            return
        print("\n" + "=" * 70)
        for k in missing:
            hint = {"logout": "nicht eingeloggt", "cf": "Cloudflare-Prüfung offen", "err": "Seite lädt nicht"}.get(_status[k], _status[k])
            print(f"⚠️  {k}: {hint}")
        print("➡️  Im geöffneten Cart-Fenster im jeweiligen Tab einloggen (mimovrste: 'Prijava', Big Bang: 'Prijavi se').")
        print("   Fenster NICHT schließen. Danach hier Enter drücken  (oder 'skip' + Enter = ohne Login weiter).")
        print("=" * 70, flush=True)
        try:
            ans = input().strip().lower()
        except EOFError:
            ans = "skip"
        if ans == "skip":
            _status["_skip"] = True
        _login_done.set()
        time.sleep(0.5)
        if ans == "skip":
            _start_stdin_reader()
            return


def _start_stdin_reader():
    """Nach dem Start: L im Bot (= Enter) prüft den Login sofort neu, 'skip' bricht eine Login-Sperre ab."""
    def run():
        while True:
            try:
                line = sys.stdin.readline()
            except Exception:  # noqa: BLE001
                return
            if not line:
                return
            if line.strip().lower() == "skip":
                _status["_skip"] = True
            _relogin_evt.set()
    threading.Thread(target=run, daemon=True, name="stdin-login").start()


_last_trigger = {}
_group_done = set()   # Gruppen (Spalte 'gruppe'), in denen schon ein Produkt gecartet wurde
_cleanup = []


def quicktask(url, log=print, checkout=False):
    """Manuell carten: Link (mimovrste/Big Bang), Big-Bang-Artikelnummer oder Produkt-ID.
    checkout=True (Discord '!checkout'): bei Auto-Bestellen AN wird 'Oddaj naročilo' geklickt."""
    raw = url.strip()
    if not raw:
        return False, "leer"
    first = raw.split()[0]
    if "mimovrste.com" in first:
        shop = "mimovrste"
    elif "bigbang.si" in first or re.fullmatch(r"\d{5,10}", first):
        shop = "bigbang"
    else:
        return False, "nur mimovrste-/Big-Bang-Links, Big-Bang-Artikelnummern oder Produkt-IDs"
    if shop not in SHOPS:
        return None, f"{shop} läuft im anderen Bot"   # None = still ignorieren, der andere Bot übernimmt
    if shop == "mimovrste":
        if checkout:
            return False, "!checkout gibt es nur für Big Bang"
        slug = first.split("?")[0].rstrip("/").split("/")[-1]
        _q.put({"url": first, "name": "QUICK " + slug[:60], "cart_group": "quick-" + slug})
        log(f"  ⚡ Quicktask angenommen: {first}")
        return True, "angenommen"
    job = resolve_bb(first)
    if not job:
        return False, "Link/Nummer nicht erkannt"
    key = job.get("code") or job.get("bb_id")
    matched = TASK_SITES.get(job.get("code"))
    base = matched or DEFAULT_SITE
    keys = ("billing", "payment_id", "shipping_id", "max_total", "qty", "profile") if matched else \
        ("billing", "payment_id", "shipping_id", "max_total", "profile")   # fremdes Produkt: 1 Stück
    for k in keys:
        if base.get(k) is not None:
            job.setdefault(k, base[k])
    job.update({"retry_s": BB_QUICK_RETRY_S, "name": ("CHECKOUT " if checkout else "QUICK ") + job["name"], "cart_group": "quick-" + key,
                "force_submit": bool(checkout)})
    _q.put(job)
    if checkout:
        mode = {"1": "AN – bestellt wirklich", "dry": "DRY – prüft nur, klickt nicht"}.get(BB_AUTO_SUBMIT, "AUS – nur bis zur Übersicht")
        log(f"  🧾 !checkout angenommen: {first} → {key} (Auto-Bestellen {mode})")
        return True, f"angenommen ({key}) – Auto-Bestellen {mode}"
    log(f"  ⚡ Quicktask angenommen: {first} → {key}")
    return True, f"angenommen ({key})"


def trigger(site):
    """Mehrere URLs desselben Produkts lösen gleichzeitig aus – pro Produktgruppe nur einmal carten (3-Min-Sperre)."""
    key = site.get("cart_group") or site["url"].split("/")[2]
    if key in _group_done:
        return
    if time.time() - _last_trigger.get(key, 0) < 180:
        return
    _last_trigger[key] = time.time()
    _q.put(site)


def login_flow():
    """Öffnet ein sichtbares Fenster mit dem Cart-Profil – einmal bei mimovrste einloggen, dann Fenster schließen."""
    pw = _sync_playwright()().start()
    ctx = _launch(pw, headless=False)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://www.mimovrste.com/", wait_until="domcontentloaded")
    bb = ctx.new_page()
    bb.goto(BB_HOME, wait_until="domcontentloaded")
    print("\n➡️  Im Fenster sind 2 Tabs offen: mimovrste und Big Bang. In BEIDEN einloggen")
    print("   (mimovrste: oben rechts 'Prijava', Big Bang: oben rechts 'Moj profil').")
    print("   Danach hier Enter drücken.\n")
    try:
        input()
    except EOFError:
        pass
    page.goto("https://www.mimovrste.com/", wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    info = _header_info(page)
    if _logged_in(page):
        print(f"✅ mimovrste eingeloggt (Header: {info}).")
    else:
        print(f"⚠️ mimovrste: Login nicht erkannt (Header: {info}). Im Fenster prüfen, ob oben noch 'Prijava' steht.")
    bb.goto(BB_HOME, wait_until="domcontentloaded")
    bb.wait_for_timeout(2500)
    for _ in range(3):
        if _bb_logged_in(bb):
            break
        print("⏳ Big Bang meldet noch 'nicht eingeloggt' – bitte im Big-Bang-Tab einloggen (oben rechts 'Prijavi se'), dann Enter.")
        try:
            input()
        except EOFError:
            break
        bb.reload(wait_until="domcontentloaded")
        bb.wait_for_timeout(2500)
    try:
        raw = bb.evaluate("""async () => (await (await fetch('/hapi/latest/auth/is-login/?continue_as_guest=1',
                               {credentials: 'include'})).json()).data""")
    except Exception as e:  # noqa: BLE001
        raw = str(e)
    print(("✅ Big Bang eingeloggt." if _bb_logged_in(bb) else "⚠️ Big Bang: Login nicht erkannt.") + f"  (Antwort: user_id={(raw or {}).get('user_id') if isinstance(raw, dict) else raw})")
    print("Login ist im Profil gespeichert – Fenster schließt sich jetzt, das ist normal.")
    ctx.close()
    pw.stop()


def test_flow(url, real_discord=None):
    """Einmal-Test: legt das Produkt unter URL jetzt in den Warenkorb (danach selbst wieder entfernen)."""
    done = threading.Event()
    def _log(m):
        print(m, flush=True)
    def _discord(content=None, embed=None):
        content = "🧪 TEST – " + (content or "").replace("@everyone", "").strip()
        print("[Discord]", content, (embed or {}).get("title", ""), flush=True)
        if real_discord:
            real_discord(content=content, embed=embed)
        if any(k in content for k in ("CHECKOUT", "fehlgeschlagen", "unklar", "SOFORT selbst")):
            done.set()
    start(_log, _discord, headless=False)
    wait_until_logged_in()
    _q.put({"url": url, "name": "TEST " + url.rstrip("/").split("/")[-1]})
    done.wait(timeout=120)
    print("\n🖥️  Das Cart-Fenster bleibt offen. Schau dir die Seite an (NICHT 'Oddaj naročilo' klicken).")
    print("   Enter drücken → Testartikel wird bei Big Bang automatisch aus dem Warenkorb entfernt, dann Ende.")
    try:
        input()
    except EOFError:
        pass
    if "bigbang.si" in url:
        _cleanup.append(url)
        _q.put({"__cleanup__": url})
        time.sleep(4)


def check_flow():
    """Prüft unsichtbar, ob das gespeicherte Cart-Profil noch eingeloggt ist."""
    pw = _sync_playwright()().start()
    ctx = _launch(pw, headless=False)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://www.mimovrste.com/", wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(3000)
    if not _pass_challenge(page, print, max_s=40):
        print("❌ Cloudflare-Prüfung nicht durch")
    info = _header_info(page)
    print(("✅ mimovrste eingeloggt" if _logged_in(page) else "❌ mimovrste NICHT eingeloggt") + f" – Header: {info}")
    page.goto(BB_HOME, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(2500)
    _pass_challenge(page, print, max_s=30)
    print("✅ Big Bang eingeloggt" if _bb_logged_in(page) else "❌ Big Bang NICHT eingeloggt")
    try:
        info = page.evaluate("""async () => {
            const p = await (await fetch('/hapi/latest/auth/profile/', {credentials: 'include'})).json();
            const c = await (await fetch('/hapi/latest/webshop/cart/', {credentials: 'include'})).json();
            const codes = (JSON.stringify((c.data || {}).parcels || []).match(/"code":"(\\d+)"/g) || []);
            const e = ((p || {}).data || {}).email || '';
            return {email: e.replace(/^(.{2}).*(@.*)$/, '$1***$2'), cart_items: codes};
        }""")
        print(f"   Big-Bang-Account im Cart-Profil: {info.get('email')} | Warenkorb: {info.get('cart_items') or 'leer'}")
    except Exception as e:  # noqa: BLE001
        print(f"   (Account-Info nicht lesbar: {e})")
    ctx.close()
    pw.stop()
