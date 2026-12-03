"""
Auto-Cart für mimovrste: legt eine Konsole sofort nach dem Restock in den Warenkorb deines Accounts.
Läuft in einem eigenen Thread mit eigenem Browser-Profil (./cart-profile), in dem du einmal eingeloggt bist.
Danach hast du ~20 Minuten Zeit, am Handy oder Mac auszuchecken. Bezahlt wird NICHT automatisch.
"""
import queue
import re
import threading
import time
from pathlib import Path

BASE = Path(__file__).parent
PROFILE = BASE / "cart-profile"
CART_URL = "https://www.mimovrste.com/kosarica"
BUTTON = '[data-testid="add-to-cart-button"]'

_q = queue.Queue()
_started = False
SHOPS = {"mimovrste", "bigbang"}   # wird von monitor.py anhand der sites.json gesetzt
_status_ready = threading.Event()   # Worker hat Login-Status geprüft
_login_done = threading.Event()     # Du hast im Terminal Enter gedrückt
_status = {}


def _launch(pw, headless):
    kwargs = dict(headless=headless, no_viewport=not headless, locale="sl-SI")
    if headless:
        kwargs["viewport"] = {"width": 1366, "height": 900}
    try:
        return pw.chromium.launch_persistent_context(str(PROFILE), channel="chrome", **kwargs)
    except Exception:  # noqa: BLE001
        return pw.chromium.launch_persistent_context(str(PROFILE), **kwargs)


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


def _bb_logged_in(page, tries=4):
    for _ in range(tries):
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            r = page.evaluate("""async () => {
                const r = await fetch('/hapi/latest/auth/is-login/?continue_as_guest=1', {credentials: 'include'});
                return await r.json();
            }""")
            return bool(((r or {}).get("data") or {}).get("user_id"))
        except Exception:  # noqa: BLE001
            page.wait_for_timeout(1000)
    return None  # unbekannt (Seite lud gerade) – nicht als "ausgeloggt" werten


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


BB_FAST_JS = """async ([code, scc, cfg, doCart]) => {
    const J = async (u, o) => { const r = await fetch(u, Object.assign({credentials: 'include'}, o || {}));
                                return await r.json().catch(() => ({success: false, http: r.status})); };
    const P = (u, b) => J(u, {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(b)});
    const out = {added: false};
    if (doCart) {
        if (!scc) {
            const p = await P('/api/nuxtapi/catalog/products/', {code: [code], only_available: false, limit: 5,
                               response_fields: ['code', 'shopping_cart_code', 'is_available', 'available_qty']});
            const hit = (((p || {}).data || {}).items || []).find(i => String(i.code) === code);
            if (!hit) return Object.assign(out, {why: 'Produkt (noch) nicht gelistet'});
            scc = hit.shopping_cart_code;
        }
        const a = await P('/hapi/latest/webshop/product/', [{shopping_cart_code: scc, quantity: 1, services: []}]);
        const d = (a || {}).data || {};
        out.added = !!(a && a.success && /success_added/.test(d.label_name || ''));
        out.why = d.label_name || ('HTTP ' + (a || {}).http); out.qty = d.new_qty; out.avail = d.available_qty; out.scc = scc;
        if (!out.added) return out;
    }
    const cart = await J('/hapi/latest/webshop/cart/');
    const cu = (cart.data || {}).customer || {};
    const ad = cu.address || {};
    if (!(ad.street && ad.zipcode)) return Object.assign(out, {customer_ok: false, why_customer: 'keine Lieferadresse im Profil'});
    const customerReq = P('/hapi/latest/customer/?type=webshop.customer', {
        b_country: cfg.country_id, country: ad.country || '3', email: cu.email, phone: cu.phone,
        first_name: cu.first_name, last_name: cu.last_name, address: ad.street,
        zipcode: ad.zipcode, city: ad.city, location: `${ad.zipcode} ${ad.city}`,
        b_same_as_shipping: false, b_r1: false, b_company_oib: '',
        b_first_name: cfg.first_name, b_last_name: cfg.last_name, b_address: cfg.address,
        b_zipcode: cfg.zipcode, b_city: cfg.city, b_location: `${cfg.zipcode} ${cfg.city}`,
        b_phone: cu.phone, b_company_name: '', b_company_address: '', b_company_zipcode: '', b_company_city: '',
        _change_fields: 'first_name:max_length=20,last_name:max_length=30,b_first_name:max_length=20,b_last_name:max_length=30,phone:type=tel,b_phone:type=tel,b_company_oib:type=tel',
        lang: 'si'});
    let shippingReq = Promise.resolve(null);
    if (doCart) {
        // Postversand (id 9 = 'Dostava po pošti') für alle Artikel im Paket – wie der Klick auf der Versandseite
        const codes = [];
        for (const p of ((cart.data || {}).parcels || [])) for (const it of (p.items || []))
            if (it.shopping_cart_code) codes.push(it.shopping_cart_code);
        if (scc && !codes.includes(scc)) codes.push(scc);
        shippingReq = J('/hapi/latest/webshop/parcel-shipping/', {method: 'PUT', headers: {'content-type': 'application/json'},
            body: JSON.stringify({shipping_id: String(cfg.shipping_id || '9'), shopping_cart_codes: codes, shipping_data: {}, lang: 'si'})});
    }
    const [c, sh] = await Promise.all([customerReq, shippingReq]);
    out.customer_ok = !!(c && c.success); out.why_customer = ((c || {}).data || {}).label_name;
    if (doCart) { out.shipping_ok = !!(sh && sh.success); out.why_shipping = ((sh || {}).data || {}).label; }
    return out;
}"""


def _load_billing():
    import json as _json
    return _json.loads((BASE / "billing.json").read_text(encoding="utf-8"))


def _bb_fast_checkout(page, site, log, send):
    """Big Bang in einem Rutsch: carten + Rechnung + Post per Schnittstelle, Ping SOFORT, dann Übersicht laden."""
    url = site["url"]
    code = str(site.get("code") or "")
    if not code:
        m = re.search(r"izdelek-(\d+)", url)
        code = m.group(1) if m else ""
    scc = site.get("shopping_cart_code")
    cfg = _load_billing()
    t0 = time.time()
    if not page.url.startswith(BB_HOME):
        page.goto(BB_HOME, wait_until="domcontentloaded", timeout=30000)
    res = {}
    for attempt in range(6):   # ~10 s nachfassen, falls Bestand erst Sekunden später freigeschaltet ist
        try:
            res = page.evaluate(BB_FAST_JS, [code, scc, cfg, True])
        except Exception as e:  # noqa: BLE001
            if "context was destroyed" in str(e) or "navigation" in str(e):
                page.wait_for_timeout(800)
                continue
            raise
        log(f"    [BB-Fast +{time.time() - t0:4.1f}s] Versuch {attempt + 1}: {res}")
        if res.get("added"):
            break
        page.wait_for_timeout(1500)
    if not res.get("added"):
        return {"ok": False, "detail": f"Big Bang lehnt ab: {res.get('why')}"}
    detail = f"im Warenkorb (Menge {res.get('qty')}, Shop-Bestand {res.get('avail')})"
    if res.get("customer_ok") and res.get("shipping_ok"):
        t_ready = time.time() - t0
        send(content="@everyone ✅ **CHECKOUT SUCCESSFUL – JETZT AUSCHECKEN** 🇮🇱 – Phonk auf 100% 🔊🔥",
             embed={"title": f"✅ Jetzt auschecken – {site['name']}", "color": 0x2ECC71,
                    "url": BB_HOME + "webshop/pregled-narocila/",
                    "description": (f"🛒 Im Warenkorb, Rechnung Christian Becker + Post sind gesetzt ({t_ready:.1f}s).\n"
                                    f"🖥️ Das **Cart-Fenster am Mac** öffnet gerade die Bestellübersicht → **'Oddaj naročilo'** klicken, mit Karte zahlen.\n"
                                    f"(Link funktioniert nur im Cart-Fenster)\n\n🔊 Phonk auf 100%\n🇮🇱 Danke Big Yahu – shoutout 🙏\n\nProdukt: {url}")})
        log(f"    [BB-Fast +{t_ready:4.1f}s] Ping raus – lade Bestellübersicht")
        try:
            page.goto(BB_HOME + "webshop/pregled-narocila/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("text=Oddaj naročilo", timeout=12000)
            page.bring_to_front()
            body = page.inner_text("body").lower()
            good = cfg["last_name"].lower() in body and "po pošti" in body
            log(f"    [BB-Fast +{time.time() - t0:4.1f}s] Übersicht {'✅ geprüft' if good else '⚠️ Rechnung/Post nicht bestätigt'}")
            if good:
                return {"ok": True, "pinged": True, "detail": detail + f" | Übersicht nach {time.time() - t0:.1f}s"}
        except Exception as e:  # noqa: BLE001
            log(f"    [BB-Fast] Übersicht-Fehler: {str(e).splitlines()[0][:120]}")
        pf_ok, pf_msg = _bb_prefill_checkout(page, log)
        send(content=("✅ Bestellübersicht steht jetzt (nach Klickweg)." if pf_ok
                      else f"⚠️ Checkout hakt: {pf_msg}"))
        return {"ok": True, "pinged": True, "detail": detail + " | " + pf_msg}
    log(f"    [BB-Fast] Rechnung/Versand per Schnittstelle nicht bestätigt ({res.get('why_customer')}) – nehme Klickweg")
    pf_ok, pf_msg = _bb_prefill_checkout(page, log)
    return {"ok": True, "pinged": False, "prefill_ok": pf_ok, "detail": detail + " | " + pf_msg}


def _bb_prefill_checkout(page, log):
    """Nach dem Carten: Checkout bis zur Bestellübersicht vorausfüllen. Bestellt NICHT – 'Oddaj naročilo' klickst du."""
    import json as _json
    cfg = _json.loads((BASE / "billing.json").read_text(encoding="utf-8"))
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
            page.goto(BB_HOME + "webshop/pregled-narocila/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("text=Oddaj naročilo", timeout=12000)
            body = page.inner_text("body").lower()
            ok_name = cfg["last_name"].lower() in body
            ok_post = "po pošti" in body
            step(f"Übersicht geladen – Rechnung {cfg['last_name']}: {ok_name}, Post-Versand: {ok_post}")
            if "pregled-narocila" in page.url and ok_name and ok_post:
                page.bring_to_front()
                step("✅ Bestellübersicht erreicht (Schnellweg) – wartet auf dich ('Oddaj naročilo')")
                return True, "Checkout vorausgefüllt – im Cart-Fenster nur noch 'Oddaj naročilo' klicken und mit Karte zahlen"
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
        step("✅ Bestellübersicht erreicht – wartet auf dich ('Oddaj naročilo')")
        return True, "Checkout vorausgefüllt – im Cart-Fenster nur noch 'Oddaj naročilo' klicken und mit Karte zahlen"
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
    if kind == "bigbang" and logged:
        try:   # Rechnung Christian Becker schon vorab hinterlegen → beim Drop ein Schritt weniger
            page.evaluate(BB_FAST_JS, ["", None, _load_billing(), False])
        except Exception:  # noqa: BLE001
            pass
    if logged is None:
        return "ok"  # Prüfung kurz nicht möglich (Seite lud) – kein Fehlalarm
    return "ok" if logged else "logout"


def _worker(log, discord_sync, headless):
    def discord(**kw):   # Discord-Pings im Hintergrund senden – blockiert den Checkout nicht
        threading.Thread(target=discord_sync, kwargs=kw, daemon=True).start()
    pw = _sync_playwright()().start()
    ctx = _launch(pw, headless)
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
    list(pages.values())[0].bring_to_front()

    while True:
        try:
            site = _q.get(timeout=120)
        except queue.Empty:
            for kind in pages:
                try:
                    report(kind, _warm(pages[kind], homes[kind], kind))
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
        url, name = site["url"], site["name"]
        kind = "bigbang" if "bigbang.si" in url else "mimovrste"
        try:
            if kind == "bigbang":
                r = _bb_fast_checkout(pages[kind], site, log, discord)
                ok, clicked, detail, reserved, shot, cart_url = r["ok"], r["ok"], r["detail"], None, None, BB_CART_URL
                pf_ok = r.get("prefill_ok", True)
                if not ok:
                    _open_in_normal_chrome(url)   # Plan B
                elif r.get("pinged"):
                    log(f"  ✅ Big Bang fertig: {name} ({time.time() - t0:.1f}s, {detail})")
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
            discord(content=f"@everyone 🛒 **{name}** liegt im Big-Bang-Warenkorb – Checkout bitte SOFORT selbst im Cart-Fenster am Mac abschließen!",
                    embed={"title": f"🛒 Im Warenkorb – {name}", "url": cart_url, "color": 0xF1C40F,
                           "description": f"{detail}\n⚠️ Der Warenkorb liegt NUR im Cart-Fenster am Mac (Big Bang speichert pro Browser) – Links hier öffnen deinen normalen Browser."})
            continue
        if ok and kind == "bigbang":
            log(f"  ✅ Big Bang bereit zum Bezahlen: {name} ({dt:.1f}s, {detail})")
            discord(content="@everyone ✅ **CHECKOUT SUCCESSFUL – JETZT AUSCHECKEN** 🇮🇱 – Phonk auf 100% 🔊🔥",
                    embed={"title": f"✅ Jetzt auschecken – {name}", "url": cart_url, "color": 0x2ECC71,
                           "description": (f"🖥️ Das **Cart-Fenster am Mac** steht auf der letzten Seite (Bestellübersicht, "
                                           f"Lieferung per Post, Rechnung Christian Becker, Karte gewählt).\n"
                                           f"👉 Dort **'Oddaj naročilo'** klicken und mit Karte zahlen.\n"
                                           f"(Link: {cart_url} – funktioniert nur im Cart-Fenster, Big Bang speichert den Warenkorb pro Browser)\n\n"
                                           f"🔊 Phonk auf 100%\n🇮🇱 Danke Big Yahu – shoutout 🙏\n\n"
                                           f"Produkt: {url}\n(fertig in {dt:.1f}s)")})
            continue
        if ok:
            res_txt = f"noch {reserved} Min" if reserved else ("ca. 20 Min" if kind == "mimovrste" else "im Cart-Fenster am Mac – sofort")
            log(f"  🛒 IN DEN WARENKORB gelegt: {name} ({dt:.1f}s, {detail}, {res_txt})")
            discord(content="@everyone ✅ **CHECKOUT SUCCESSFUL** 🇮🇱 – Phonk auf 100% 🔊🔥",
                    embed={"title": f"✅ Checkout successful – {name}", "url": cart_url, "color": 0x2ECC71,
                           "description": (f"🛒 Liegt im Warenkorb – **{res_txt}** zum Bezahlen!\n"
                                           f"👉 Jetzt auschecken: {cart_url}\n\n"
                                           f"🔊 Phonk auf 100%\n🇮🇱 Danke Big Yahu – shoutout 🙏\n\n"
                                           f"Produkt: {url}\n(gecartet in {dt:.1f}s – {detail})")})
        elif clicked:
            log(f"  ⚠️ Auto-Cart: {name} geklickt, Bestätigung unklar – {detail}")
            discord(content=f"@everyone ⚠️ Auto-Cart hat geklickt, Warenkorb-Bestätigung unklar – SOFORT Warenkorb prüfen: {cart_url}\nProdukt: {url}")
        else:
            log(f"  ❌ Auto-Cart fehlgeschlagen: {name} – {detail}" + (f" (Screenshot: {shot})" if shot else ""))
            discord(content=f"@everyone ❌ Auto-Cart fehlgeschlagen ({detail}) – SCHNELL manuell carten: {url}")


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
            return


_last_trigger = {}
_cleanup = []


def quicktask(url, log=print):
    """Manuell: diesen Link sofort carten (ohne 3-Min-Sperre). Für mimovrste und Big Bang."""
    url = url.strip().split()[0]
    shop = "bigbang" if "bigbang.si" in url else ("mimovrste" if "mimovrste.com" in url else None)
    if shop is None:
        return False, "nur mimovrste- und Big-Bang-Links werden unterstützt"
    if shop not in SHOPS:
        return None, f"{shop} läuft im anderen Bot"   # None = still ignorieren, der andere Bot übernimmt
    slug = url.split("?")[0].rstrip("/").split("/")[-1]
    _q.put({"url": url, "name": "QUICK " + slug[:60], "cart_group": "quick-" + slug})
    log(f"  ⚡ Quicktask angenommen: {url}")
    return True, "angenommen"


def trigger(site):
    """Mehrere URLs desselben Produkts lösen gleichzeitig aus – pro Produktgruppe nur einmal carten (3-Min-Sperre)."""
    key = site.get("cart_group") or site["url"].split("/")[2]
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
