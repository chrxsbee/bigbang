"""Auto-Checkout für die Shop-Monitore (priv.huncho) – zuerst hifi.lu.

Ablauf bei Restock (Status kommt aus monitor.hifi_parse: states=inStock):
  Produktseite ist schon offen (Monitor hat sie gerade geladen) → 'Jetzt kaufen'
  → Warenkorb: fremde Artikel kurz raus, Menge setzen, Limit prüfen
  → /bestellen/lieferadresse (Adresse aus dem hifi-Konto, sonst aus profiles.csv) → Weiter
  → /bestellen/versandart: DPD + frühester Liefertag → Weiter
  → /bestellen/zahlung: Zahlart aus profiles.csv (visa/mastercard/amex/paypal), AGB-Haken
  → DRY: hier stoppen und pingen  |  AN: 'Bezahlen' → Saferpay-Seite → Ping: Karte + 3-D-Secure selbst bestätigen

Kartendaten gibt der Bot nie ein: Die Karte tippst du auf der Saferpay-Seite selbst ein (Chrome-Autofill geht),
danach bestätigst du 3-D Secure in der Banking-App. Bis zu dieser Seite läuft alles automatisch.
Vorbild: mimovrste-/Big-Bang-Auto-Cart (autocart.py) und der MediaMarkt-Bot (ein Klick pro Warenkorb, danach
kein automatisches Wiederholen; Ergebnis nur 'bestätigt', wenn die Seite es zeigt).
"""
import csv
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).parent
PROFILES = BASE / "profiles.csv"
ORDERS = BASE / "shop_orders.json"
DEBUG = BASE / "cart-debug"

HIFI = "https://www.hifi.lu"
HIFI_CART = HIFI + "/de/einkaufskorb"
HIFI_ADDRESS = HIFI + "/de/bestellen/lieferadresse"
HIFI_TEST = {"name": "WARM-UP Switch OLED", "url": HIFI + "/de/p/B1166895-switch-oled-konsole-weiss",
             "code": "B1166895", "checkout": "dry", "qty": 1, "max_total": 2000}
PAY_LABELS = {"visa": "Visa", "mastercard": "Mastercard", "master": "Mastercard", "amex": "American Express",
              "americanexpress": "American Express", "paypal": "PayPal", "bancontact": "Bancontact"}
MODE_NAMES = {"0": "AUS", "dry": "DRY", "1": "AN"}

BLUE, GREEN, RED, YELLOW = 0x3FB4FF, 0x2ECC71, 0xE74C3C, 0xF1C40F


# ------------------------------------------------------------------ Profile / Bestellungen
def load_profile(name=None):
    """Zeile aus profiles.csv (Trenner ';'). name leer → erstes echtes Profil (nicht 'konto')."""
    try:
        with open(PROFILES, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f, delimiter=";"))
    except OSError:
        return {}
    rows = [r for r in rows if (r.get("profil") or "").strip().lower() not in ("", "konto")]
    if name:
        rows = [r for r in rows if (r.get("profil") or "").strip().lower() == name.strip().lower()] or rows
    return {k: (v or "").strip() for k, v in (rows[0] if rows else {}).items() if k}


def _orders():
    try:
        return json.loads(ORDERS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def orders_done(code):
    return len(_orders().get(str(code), []))


def _order_mark(code, info):
    d = _orders()
    d.setdefault(str(code), []).append({"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), **info})
    ORDERS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def embed(title, color, product, fields=()):
    return {"author": {"name": "priv.huncho"}, "title": title, "color": color, "description": product,
            "fields": [{"name": n, "value": str(v)[:1000] or "–", "inline": i} for n, v, i in fields],
            "footer": {"text": "priv.huncho"}, "timestamp": datetime.now(timezone.utc).isoformat()}


# ------------------------------------------------------------------ hifi.lu
JS_HEADER_LOGIN = """() => {
    // Konto-Button oben rechts: eingeloggt = Vorname (z.B. 'Christian'), ausgeloggt = 'Anmelden'
    const b = document.querySelector('button[aria-label*="My Account"], button[aria-label*="Mon compte"], button[aria-label*="Mein Konto"]');
    if (b) { const bt = (b.innerText || '').trim(); if (!bt) return null; return !/^(Anmelden|Se connecter|Log in|Login|Connexion)$/i.test(bt); }
    const h = document.querySelector('header'); if (!h) return null;
    const t = h.innerText || '';
    if (/\\bAnmelden\\b|\\bSe connecter\\b|\\bLog in\\b/i.test(t)) return false;
    return true; }"""

JS_CART = r"""() => {
    const rows = [];
    for (const b of document.querySelectorAll('main button')) {
        if (!/^\s*Entfernen\s*$/i.test(b.innerText || '')) continue;
        let box = b; for (let i = 0; i < 8 && box && !box.querySelector('a[href*="/p/"]'); i++) box = box.parentElement;
        if (!box) continue;
        const a = box.querySelector('a[href*="/p/"]');
        const m = (a.getAttribute('href') || '').match(/\/p\/([A-Za-z0-9]+)/);
        const minus = [...box.querySelectorAll('button')].find(x => (x.getAttribute('aria-label') || x.innerText || '').trim() === 'Minus');
        let qty = 1;
        if (minus) { const n = (minus.parentElement.innerText || '').match(/\d+/); if (n) qty = +n[0]; }
        rows.push({code: m ? m[1] : '', name: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 60),
                   href: a.getAttribute('href'), qty});
    }
    const tot = (document.querySelector('main').innerText.match(/Gesamt\s*\n*\s*([\d.\s]+,\d{2})\s*€/g) || []).pop() || '';
    const total = parseFloat(((tot.match(/([\d.\s]+,\d{2})/) || [,''])[1]).replace(/[.\s]/g, '').replace(',', '.')) || null;
    return {rows, total, empty: /Ihr Warenkorb ist leer|Warenkorb ist leer/i.test(document.body.innerText)}; }"""

JS_CART_CLICK = r"""([code, what]) => {
    for (const b of document.querySelectorAll('main button')) {
        const label = (b.getAttribute('aria-label') || b.innerText || '').trim();
        if (label !== what) continue;
        let box = b; for (let i = 0; i < 8 && box && !box.querySelector('a[href*="/p/"]'); i++) box = box.parentElement;
        const a = box && box.querySelector('a[href*="/p/"]');
        if (a && (a.getAttribute('href') || '').includes('/p/' + code)) { b.click(); return true; }
    }
    return false; }"""

JS_SHIPPING = r"""() => {
    const btns = [...document.querySelectorAll('main button')];
    const dpd = btns.find(b => /DPD|Chronopost/.test(b.innerText || '') && !b.disabled);
    if (dpd && !/border-primary/.test(dpd.className)) { dpd.click(); return {step: 'method'}; }
    const days = btns.filter(b => /^\s*(Mo|Di|Mi|Do|Fr|Sa|So)\s*\d+/.test(b.innerText || '') && !b.disabled);
    if (!days.length) return {step: 'nodays'};
    const sel = days.find(b => /border-primary|bg-primary/.test(b.className));
    if (!sel) { days[0].click(); return {step: 'day', day: days[0].innerText.replace(/\s+/g, ' ').trim()}; }
    const w = btns.find(b => /^\s*Weiter\s*$/.test(b.innerText || ''));
    if (w && !w.disabled) { w.click(); return {step: 'next', day: sel.innerText.replace(/\s+/g, ' ').trim()}; }
    return {step: 'wait'}; }"""

JS_PAYMENT = r"""(label) => {
    const btns = [...document.querySelectorAll('main button')];
    const pm = btns.find(b => (b.innerText || '').trim() === label);
    if (!pm) return {ok: false, why: 'Zahlart ' + label + ' nicht gefunden'};
    if (!/primary/.test(pm.className)) pm.click();
    // AGB-Haken: Radix-Checkbox (button role=checkbox) oder normales input
    let terms = null;
    const box = [...document.querySelectorAll('main [role=checkbox]')]
        .find(b => /einverstanden|Geschäftsbedingungen/i.test(((b.closest('div') || b.parentElement || {}).innerText) || ''));
    if (box) {
        const on = box.getAttribute('aria-checked') === 'true' || box.getAttribute('data-state') === 'checked';
        if (!on) { box.click(); terms = 'geklickt'; } else terms = true;
    } else {
        const cb = document.querySelector('main input[type=checkbox]');
        terms = cb ? cb.checked : true;
        if (cb && !cb.checked) { (cb.closest('label') || cb).click(); terms = 'geklickt'; }
    }
    const txt = document.querySelector('main').innerText;
    const tot = (txt.match(/Gesamt\s*\n*\s*([\d.\s]+,\d{2})\s*€/g) || []).pop() || '';
    const total = parseFloat(((tot.match(/([\d.\s]+,\d{2})/) || [,''])[1]).replace(/[.\s]/g, '').replace(',', '.')) || null;
    const pay = btns.find(b => /^\s*Bezahlen\s*$/.test(b.innerText || ''));
    return {ok: true, selected: /primary/.test(pm.className), terms, total, payReady: !!(pay && !pay.disabled)}; }"""


# Fängt die Antwort von submitOrder (Next.js Server Action) ab: {saferpayRedirectUrl | worldlineRedirectUrl | …}
# → Zahlungslink sofort, ohne auf das Laden von Saferpay/PayPal im Browser zu warten.
JS_ORDER_HOOK = r"""() => {
    if (window.__hfHook) return true; window.__hfHook = true; window.__payRedirect = null; window.__orderStatus = null;
    const of = window.fetch;
    window.fetch = async function (i, o) {
        const r = await of.apply(this, arguments);
        try {
            const h = o && o.headers ? (o.headers instanceof Headers ? Object.fromEntries(o.headers) : o.headers) : {};
            if (h['Next-Action'] || h['next-action']) {
                r.clone().text().then(t => {
                    const m = t.match(/"(?:saferpay|worldline|multisafepay|buyway|almapay)RedirectUrl":"(https?:[^"]+)"/);
                    if (m) window.__payRedirect = m[1].replace(/\u0026/g, '&');
                    const st = t.match(/"status":"(ACCEPTED|UNCERTAIN|REJECTED|REDIRECT)"/);
                    if (st) { window.__orderStatus = st[1]; window.__orderResp = t.slice(0, 4000); }
                    if (!m) { const pp = t.match(/"(?:ecommerceFormUrl|[a-zA-Z]*[Uu]rl)":"(https:\/\/[^"]*paypal[^"]*)"/); if (pp) window.__payRedirect = pp[1]; }
                }).catch(() => {});
            }
        } catch (e) {}
        return r;
    };
    return true; }"""


class HifiCheckout:
    def __init__(self, get_ctx, log, notify):
        self.get_ctx, self.log, self.notify = get_ctx, log, notify
        self.ready = False          # Warm-up/Login geprüft
        self.logged = None
        self.cart_clean = False     # Warm-up: keine fremden Artikel im Warenkorb → Warenkorb-Schritt überspringen

    # ---------- Hilfen
    def _page(self, hint=None):
        if hint is not None and not hint.is_closed():
            return hint
        ctx = self.get_ctx()
        return ctx.pages[0] if ctx.pages else ctx.new_page()

    def _wait_text(self, page, patterns, timeout=8.0):
        """Wartet, bis einer der Texte (Regex) auf der Seite steht. Rückgabe: Index oder -1."""
        end = time.time() + timeout
        while time.time() < end:
            try:
                txt = page.evaluate("() => document.body.innerText")
            except Exception:  # noqa: BLE001
                txt = ""
            for i, p in enumerate(patterns):
                if re.search(p, txt, re.I):
                    return i
            page.wait_for_timeout(120)
        return -1

    def _wait_url(self, page, part, timeout=12.0):
        end = time.time() + timeout
        while time.time() < end:
            if part in (page.url or ""):
                return True
            page.wait_for_timeout(100)
        return False

    def _shot(self, page, tag):
        try:
            DEBUG.mkdir(exist_ok=True)
            p = DEBUG / f"hifi-{tag}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.png"
            page.screenshot(path=str(p))
            return p.name
        except Exception:  # noqa: BLE001
            return None

    # ---------- Login
    def is_logged_in(self, page):
        try:
            if "hifi.lu" not in (page.url or ""):
                page.goto(HIFI + "/de/", wait_until="domcontentloaded", timeout=30000)
            for _ in range(20):
                r = page.evaluate(JS_HEADER_LOGIN)
                if r is not None:
                    return r
                page.wait_for_timeout(250)
        except Exception:  # noqa: BLE001
            pass
        return None

    def auto_login(self, page, prof):
        """hifi.lu-Login: /de/anmeldung → Formular POST an https://api.hifi.lu/authorizationserver/login
        (SAP-Commerce-OAuth, Felder: _csrf [hidden], username [hidden, wird aus dem sichtbaren E-Mail-Feld befüllt],
        password). Danach Redirect zurück auf www.hifi.lu, Konto-Button zeigt den Vornamen."""
        email, pw = prof.get("email"), prof.get("passwort")
        if not (email and pw):
            self.log("  🔑 hifi.lu: kein email/passwort in profiles.csv – Auto-Login übersprungen")
            return False
        self.log(f"  🔑 hifi.lu: Auto-Login als {email} …")
        try:
            page.goto(HIFI + "/de/anmeldung", wait_until="domcontentloaded", timeout=30000)
            form = page.locator("form[action*='authorizationserver/login']").first
            form.wait_for(state="visible", timeout=12000)
            vis = form.locator("input[type=text], input[type=email]").first
            vis.fill(email)
            form.locator("input[name=password]").fill(pw)
            form.evaluate("(f, e) => { const u = f.querySelector('input[name=username]'); if (u && !u.value) u.value = e; }", email)
            form.locator("button[type=submit]").first.click(timeout=5000)
            for _ in range(60):
                page.wait_for_timeout(400)
                u = page.url or ""
                if "www.hifi.lu" in u and "/anmeldung" not in u:
                    if self.is_logged_in(page):
                        self.log("  🔑 hifi.lu: Auto-Login ✅")
                        return True
                txt = ""
                try:
                    txt = page.evaluate("() => document.body.innerText")
                except Exception:  # noqa: BLE001
                    pass
                if re.search(r"(falsch|ungültig|incorrect|invalide|nicht korrekt|bad credentials)", txt, re.I):
                    self.log("  🔑 hifi.lu: Login abgelehnt – E-Mail/Passwort in profiles.csv prüfen")
                    return False
        except Exception as e:  # noqa: BLE001
            self.log(f"  🔑 hifi.lu: Auto-Login Fehler: {str(e).splitlines()[0][:100]}")
        shot = self._shot(page, "login")
        self.log(f"  🔑 hifi.lu: Auto-Login ❌ (Seite: {(page.url or '').split('?')[0]}"
                 + (f", Screenshot cart-debug/{shot}" if shot else "") + ") – bitte einmal im Fenster selbst einloggen")
        return False

    def ensure_login(self, page, prof, wait_max=0):
        ok = self.is_logged_in(page)
        if ok:
            self.logged = True
            return True
        if self.auto_login(page, prof):
            self.logged = True
            return True
        if wait_max <= 0:
            self.logged = False
            return False
        self.log(f"  ⛔ hifi.lu nicht eingeloggt – Checkout pausiert. Im hifi-Fenster einloggen (wartet bis zu {wait_max // 60} Min) …")
        try:
            self.notify(content="⛔ hifi.lu: Bot-Fenster nicht eingeloggt – bitte einloggen, sonst kein Auto-Checkout")
            page.bring_to_front()
            page.goto(HIFI + "/de/anmeldung", wait_until="domcontentloaded", timeout=30000)
        except Exception:  # noqa: BLE001
            pass
        end = time.time() + wait_max
        while time.time() < end:
            page.wait_for_timeout(5000)
            try:
                if "hifi.lu" in (page.url or "") and page.evaluate(JS_HEADER_LOGIN):
                    self.log("  ✅ hifi.lu eingeloggt – geht weiter")
                    self.logged = True
                    return True
            except Exception:  # noqa: BLE001
                pass
        self.log("  ⚠️ hifi.lu: weiter ohne Login – Auto-Checkout erst nach Login möglich (Monitor läuft)")
        self.logged = False
        return False

    # ---------- Warenkorb
    def add_to_cart(self, page, site, t0):
        if site["code"] not in (page.url or "") :
            page.goto(site["url"], wait_until="domcontentloaded", timeout=30000)
        btn = page.locator("main button:has-text('Jetzt kaufen')").first
        btn.wait_for(state="visible", timeout=8000)
        btn.click(timeout=5000)
        i = self._wait_text(page, [r"erfolgreich hinzugef", r"Unzureichender Lagerbestand|Hoppla|nicht verfügbar"], 8)
        if i == 0:
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Im Warenkorb ✅")
            return True, "hinzugefügt"
        why = "Shop meldet: unzureichender Lagerbestand" if i == 1 else "keine Bestätigung nach 'Jetzt kaufen'"
        self.log(f"    [hifi +{time.time() - t0:4.1f}s] Carten ❌ {why}")
        return False, why

    def prepare_cart(self, page, site, t0):
        """Warenkorb: fremde Artikel raus (werden gemerkt und später wieder reingelegt), Menge setzen.
        Rückgabe (ok, info, removed[], total)."""
        page.goto(HIFI_CART, wait_until="domcontentloaded", timeout=30000)
        removed = []
        info = {"rows": []}
        for _ in range(40):
            info = page.evaluate(JS_CART)
            if info["rows"] or info["empty"]:
                break
            page.wait_for_timeout(150)
        code, want = str(site["code"]), max(1, int(site.get("qty") or 1))
        for r in [r for r in info["rows"] if r["code"] and r["code"] != code]:
            if page.evaluate(JS_CART_CLICK, [r["code"], "Entfernen"]):
                removed.append(r)
                page.wait_for_timeout(600)
        if removed:
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Fremde Artikel kurz entfernt: " + ", ".join(r["name"] or r["code"] for r in removed))
        for _ in range(12):   # Menge angleichen
            info = page.evaluate(JS_CART)
            mine = next((r for r in info["rows"] if r["code"] == code), None)
            if not mine:
                return False, "Produkt nicht im Warenkorb", removed, None
            if mine["qty"] == want:
                break
            page.evaluate(JS_CART_CLICK, [code, "Plus" if mine["qty"] < want else "Minus"])
            page.wait_for_timeout(700)
        info = page.evaluate(JS_CART)
        mine = next((r for r in info["rows"] if r["code"] == code), {"qty": "?"})
        if mine["qty"] != want:
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Menge {want} nicht möglich – Shop lässt {mine['qty']} zu")
        return True, f"{mine['qty']}× im Warenkorb", removed, info.get("total")

    def readd(self, page, removed):
        """Vorher entfernte fremde Artikel wieder in den Warenkorb legen (nach Warm-up/Checkout, nicht zeitkritisch)."""
        for r in removed:
            try:
                page.goto(HIFI + r["href"] if r["href"].startswith("/") else r["href"], wait_until="domcontentloaded", timeout=30000)
                for _ in range(max(1, int(r.get("qty") or 1))):
                    page.locator("main button:has-text('Jetzt kaufen')").first.click(timeout=6000)
                    self._wait_text(page, [r"erfolgreich hinzugef", r"Lagerbestand|Hoppla"], 6)
                self.log(f"  ↩️ hifi.lu: {r['name'] or r['code']} wieder in den Warenkorb gelegt")
            except Exception as e:  # noqa: BLE001
                self.log(f"  ↩️ hifi.lu: {r['name'] or r['code']} konnte nicht zurückgelegt werden ({str(e).splitlines()[0][:60]})")

    def remove(self, page, code):
        try:
            page.goto(HIFI_CART, wait_until="domcontentloaded", timeout=30000)
            for _ in range(30):
                info = page.evaluate(JS_CART)
                if info["rows"] or info["empty"]:
                    break
                page.wait_for_timeout(150)
            if page.evaluate(JS_CART_CLICK, [str(code), "Entfernen"]):
                page.wait_for_timeout(1000)
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    # ---------- Checkout-Schritte
    def _fill_address(self, page, prof, t0):
        """Nur falls das Konto keine Adresse hat: Felder aus profiles.csv (Rechnung = Lieferung)."""
        vals = page.evaluate("""() => Object.fromEntries(['firstName','lastName','deliveryStreet','deliveryStreetNumber',
            'deliveryFormattedLocation','phone'].map(n => [n, (document.querySelector('[name="' + n + '"]') || {}).value || '']))""")
        if all(vals.get(k) for k in ("firstName", "lastName", "deliveryStreet", "deliveryFormattedLocation")):
            return True
        street = prof.get("strasse", "")
        m = re.match(r"^(.*?)[\s,]+(\d+\s*[a-zA-Z]?)$", street)
        st, nr = (m.group(1), m.group(2)) if m else (street, prof.get("hausnummer", ""))
        self.log(f"    [hifi +{time.time() - t0:4.1f}s] Adresse aus profiles.csv eintragen")
        land = (prof.get("land") or "DE").upper()
        try:
            page.locator("main select").first.select_option(land)
        except Exception:  # noqa: BLE001
            pass
        for name, v in (("firstName", prof.get("vorname")), ("lastName", prof.get("nachname")),
                        ("deliveryStreetNumber", nr), ("phone", prof.get("telefon"))):
            if v and not vals.get(name):
                page.locator(f"[name='{name}']").first.fill(v)
        # hifi verlangt beim Ort das Format "PLZ - Ort" (z.B. "12345 - Musterstadt")
        loc = f"{prof.get('plz', '')} - {prof.get('ort', '')}".strip(" -")
        for name, v in (("deliveryStreet", st), ("deliveryFormattedLocation", loc)):
            if v and not vals.get(name):   # Autocomplete-Felder: Text eintragen und weiter – kein Warten auf Vorschläge
                f = page.locator(f"[name='{name}']").first
                f.fill(v)
                f.press("Escape")
        page.wait_for_timeout(120)
        err = page.evaluate("""() => [...document.querySelectorAll('main p, main span, main div')]
            .filter(e => e.children.length === 0 && /nicht das richtige Format|Pflichtfeld|erforderlich|ungültig/i.test(e.innerText || ''))
            .map(e => e.innerText.trim()).slice(0, 3)""")
        if err:
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Adresse: Shop meldet: " + " | ".join(err))
        if not prof.get("telefon"):
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] ⚠️ telefon fehlt in profiles.csv")
        return not err

    def checkout(self, site, prof, mode, page_hint=None, warm=False):
        """Kompletter Ablauf. Rückgabe dict: result ∈ ordered|dry|blocked|failed|soldout, detail, timings."""
        page = self._page(page_hint)
        t0 = time.time()
        name = site.get("name", site["code"])
        limit = float(site.get("max_total") or 0)
        pay = PAY_LABELS.get((site.get("zahlung") or prof.get("zahlung") or "visa").lower().replace(" ", ""), "Visa")
        res = {"result": "failed", "detail": "", "removed": []}
        try:
            if self.logged is False and not self.ensure_login(page, prof):
                res["detail"] = "nicht eingeloggt"
                return res
            ok, why = self.add_to_cart(page, site, t0)
            if not ok:
                res.update(result="soldout" if "Lagerbestand" in why else "failed", detail=why)
                return res
            t_cart = time.time() - t0
            total = None
            if self.cart_clean and int(site.get("qty") or 1) == 1 and not warm:
                self.log(f"    [hifi +{time.time() - t0:4.1f}s] Warenkorb sauber → direkt zur Kasse")
            else:
                ok, info, removed, total = self.prepare_cart(page, site, t0)
                res["removed"] = removed
                if not ok:
                    res["detail"] = info
                    return res
            page.goto(HIFI_ADDRESS, wait_until="domcontentloaded", timeout=30000)
            if "login" in (page.url or "") or "anmelden" in (page.url or ""):
                self.logged = False
                res["detail"] = "Checkout verlangt Login"
                return res
            page.locator("[name='firstName']").first.wait_for(timeout=10000)
            if not self._fill_address(page, prof, t0):
                res["detail"] = "Adresse vom Shop nicht akzeptiert (profiles.csv prüfen)"
                res["shot"] = self._shot(page, "adresse")
                return res
            page.locator("main button[type=submit]:has-text('Weiter')").first.click(timeout=5000)
            if not self._wait_url(page, "/versandart", 12):
                res["detail"] = "Adresse nicht angenommen (bleibt auf Lieferadresse)"
                res["shot"] = self._shot(page, "adresse")
                return res
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Adresse ✅ → Versand")
            day = ""
            for _ in range(80):
                st = page.evaluate(JS_SHIPPING)
                day = st.get("day", day)
                if st["step"] == "next":
                    break
                if st["step"] == "nodays":
                    page.wait_for_timeout(150)
                    continue
                page.wait_for_timeout(150)
            if not self._wait_url(page, "/zahlung", 12):
                res["detail"] = "Versandschritt hängt (kein Liefertag wählbar?)"
                res["shot"] = self._shot(page, "versand")
                return res
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Versand DPD, Liefertag {day or '–'} ✅ → Zahlung")
            pr = {}
            for _ in range(60):
                pr = page.evaluate(JS_PAYMENT, pay)
                if pr.get("ok") and pr.get("selected") and pr.get("payReady") and pr.get("terms") in (True, "geklickt"):
                    break
                page.wait_for_timeout(150)
            t_ready = time.time() - t0
            total = pr.get("total") or total
            n_items = page.evaluate("""() => { const m = (document.querySelector('main').innerText.match(/Zwischensumme \\((\\d+) Artikel\\)/) || []); return m[1] ? +m[1] : null; }""")
            if n_items and n_items != int(site.get("qty") or 1):
                res.update(result="blocked", detail=f"Warenkorb hat {n_items} Artikel statt {site.get('qty') or 1} – nicht bestellt")
                self.cart_clean = False
                return res
            res.update(total=total, t_cart=t_cart, t_ready=t_ready, pay=pay, day=day)
            if not pr.get("ok"):
                res["detail"] = pr.get("why", "Zahlungsseite unklar")
                return res
            self.log(f"    [hifi +{t_ready:4.1f}s] Zahlung {pay} gewählt, AGB ✓, Gesamt {total} € – bereit für 'Bezahlen'")
            if limit and total and total > limit:
                res.update(result="blocked", detail=f"Gesamt {total:.2f} € über Limit {limit:.0f} €")
                return res
            if warm or mode != "1":
                res.update(result="dry", detail=f"bis 'Bezahlen' in {t_ready:.1f}s")
                return res
            # ---- AN: genau ein Klick auf 'Bezahlen', danach nichts automatisch wiederholen
            try:
                page.evaluate(JS_ORDER_HOOK)
            except Exception:  # noqa: BLE001
                pass
            page.locator("main button:has-text('Bezahlen')").first.click(timeout=5000)
            end = time.time() + 25
            where = ""
            while time.time() < end:
                try:   # Zahlungslink direkt aus der submitOrder-Antwort (schneller als der Browser-Redirect)
                    early = page.evaluate("() => window.__payRedirect")
                except Exception:  # noqa: BLE001
                    early = None
                if early:
                    where = early
                    res["early"] = True
                    break
                u = page.url or ""
                if "paypal" in u or "/bestaetigung" in u or "/confirmation" in u or "/bestellen/uebersicht" in u:
                    where = u
                    break
                if "saferpay" in u:
                    where = u
                    if pay != "PayPal":   # Karte: Saferpay-Seite ist das Ziel; PayPal: weiter bis paypal.com warten
                        break
                page.wait_for_timeout(150)
            res["t_pay"] = time.time() - t0
            res["pay_url"] = where
            try:   # Antwort von submitOrder einmal ablegen (Aufbau für den schnellen Zahlungslink)
                resp = page.evaluate("() => window.__orderResp")
                if resp:
                    DEBUG.mkdir(exist_ok=True)
                    (DEBUG / f"hifi-submitorder-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt").write_text(resp, encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
            if where:
                res.update(result="ordered", detail=("Zahlungslink aus submitOrder" if res.get("early") else
                                                     "Saferpay-Zahlungsseite offen" if "saferpay" in where else
                                                     "PayPal offen" if "paypal" in where else "Bestellung bestätigt"))
            else:
                res.update(result="unknown", detail="nach 'Bezahlen' keine Zahlungsseite erkannt – Fenster prüfen")
                res["shot"] = self._shot(page, "bezahlen")
            BUSY.add(page)   # Zahlungsseite offen lassen – der Monitor prüft ab jetzt in einem anderen Tab
            try:
                page.bring_to_front()
            except Exception:  # noqa: BLE001
                pass
            return res
        except Exception as e:  # noqa: BLE001
            res["detail"] = f"Fehler: {str(e).splitlines()[0][:140]}"
            res["shot"] = self._shot(page, "fehler")
            return res

    # ---------- Warm-up beim Start
    def warmup(self, prof):
        """Test-Checkout mit lieferbarem Produkt bis vor 'Bezahlen', Produkt wieder raus. Bestellt nie."""
        ctx = self.get_ctx()
        page = ctx.new_page()
        try:
            self.log(f"  🔥 hifi.lu Warm-up startet ({HIFI_TEST['name']}) …")
            if not self.ensure_login(page, prof, wait_max=900):
                return False
            r = self.checkout(HIFI_TEST, prof, "dry", page_hint=page, warm=True)
            gone = self.remove(page, HIFI_TEST["code"])
            self.cart_clean = gone and not r.get("removed")
            if r.get("removed"):
                self.readd(page, r["removed"])
            ok = r["result"] == "dry"
            self.log(f"  🔥 hifi.lu Warm-up {'✅ OK' if ok else '⚠️ ' + r.get('detail', '')} "
                     f"(bis Zahlung {r.get('t_ready', 0):.1f}s)" + (" – Testartikel wieder raus" if gone else " – ⚠️ Testartikel noch im Warenkorb")
                     + (" – Warenkorb leer → Drop-Checkout überspringt den Warenkorb-Schritt" if self.cart_clean
                        else " – fremde Artikel im Warenkorb kosten beim Drop ca. 1–2 s"))
            self.ready = ok
            return ok
        finally:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------ Einstieg aus monitor.py
_hifi = {}
BUSY = set()   # Tabs mit offener Zahlungsseite – monitor.fetch_browser nimmt dann einen anderen Tab


def hifi_for(get_ctx, log, notify):
    if "x" not in _hifi:
        _hifi["x"] = HifiCheckout(get_ctx, log, notify)
    return _hifi["x"]


def startup(sites, get_ctx, log, notify):
    """Beim Monitor-Start: Warm-up, wenn mindestens ein hifi-Produkt im Modus DRY/AN ist."""
    armed = [s for s in sites if s.get("api") == "hifi" and s.get("enabled", True) and str(s.get("checkout", "0")) in ("dry", "1")]
    if not armed:
        return
    log("  🛒 hifi.lu Auto-Checkout: " + ", ".join(f"{s['name']} [{MODE_NAMES[str(s['checkout'])]}]" for s in armed))
    h = hifi_for(get_ctx, log, notify)
    prof = load_profile(armed[0].get("profil"))
    if not prof:
        log("  ⚠️ profiles.csv leer – Checkout nutzt nur die Adresse aus dem hifi-Konto")
    h.warmup(prof)


def trigger(site, page_hint, get_ctx, log, notify):
    """Restock erkannt (states=inStock) → Checkout. Läuft im Browser-Thread des Monitors (Playwright-Regel)."""
    mode = str(site.get("checkout", "0"))
    if mode not in ("dry", "1"):
        return None
    code = str(site["code"])
    max_orders = int(site.get("max_orders") or 1)
    if mode == "1" and max_orders < 99 and orders_done(code) >= max_orders:
        log(f"  🛒 {site['name']}: schon {orders_done(code)}× bestellt (max {max_orders}) – kein neuer Checkout")
        return None
    h = hifi_for(get_ctx, log, notify)
    prof = load_profile(site.get("profil"))
    log(f"  ▶ Task-Start: {site['name']} [{MODE_NAMES[mode]}]")
    r = h.checkout(site, prof, mode, page_hint=page_hint)
    tim = (f"Carted {r.get('t_cart', 0):.1f}s · Zahlung bereit {r.get('t_ready', 0):.1f}s"
           + (f" · Bezahlen {r.get('t_pay', 0):.1f}s" if r.get("t_pay") else ""))
    tot = f"{r['total']:.2f} €" if r.get("total") else "–"
    if r["result"] == "ordered":
        _order_mark(code, {"total": r.get("total"), "detail": r["detail"], "pay": r.get("pay")})
        log(f"  ✅ hifi.lu Bestellung abgeschickt: {site['name']} – {r['detail']} ({tim})")
        if r.get("pay") == "PayPal" and r.get("pay_url"):
            log(f"  💸 PayPal-Checkout: {r['pay_url']}")
            notify(content="@everyone", embed={**embed("Checkout – PayPal bestätigen 💸", YELLOW, site["name"], [
                ("Total", tot, True), ("Payment", "PayPal", True), ("Lieferung", f"DPD · {r.get('day') or '–'}", True),
                ("Speed", tim, False),
                ("Jetzt", "Link öffnen (Handy oder Mac) und in PayPal 'Zahlung bestätigen' – Fenster am Mac ist auch offen", False)]),
                "url": r["pay_url"]})
            notify(content=f"💸 PayPal-Checkout {site['name']}: {r['pay_url']}")
        else:
            notify(content="@everyone", embed=embed("Checkout – Zahlung offen 💳", YELLOW, site["name"], [
                ("Total", tot, True), ("Payment", r.get("pay", "–"), True), ("Lieferung", f"DPD · {r.get('day') or '–'}", True),
                ("Speed", tim, False),
                ("Jetzt", "Im hifi-Fenster am Mac Karte eingeben + 3-D Secure in der Banking-App bestätigen", False)]))
            if r.get("pay_url"):
                log(f"  💳 Zahlungsseite: {r['pay_url']}")
                notify(content=f"💳 Zahlungslink {site['name']}: {r['pay_url']}")
    elif r["result"] == "dry":
        log(f"  🧪 hifi.lu DRY-RUN: {site['name']} – bis 'Bezahlen' ({tim}), nicht bestellt")
        notify(embed=embed("Checkout Ready (DRY) 🛒", BLUE, site["name"], [
            ("Total", tot, True), ("Payment", r.get("pay", "–"), True), ("Speed", tim, False),
            ("Next", "Im hifi-Fenster 'Bezahlen' klicken, wenn du kaufen willst (Modus AN macht das selbst)", False)]))
    elif r["result"] == "unknown":
        log(f"  ⚠️ hifi.lu {site['name']}: {r['detail']}")
        notify(content="@everyone", embed=embed("Checkout – Status unklar ⚠️", YELLOW, site["name"], [
            ("Info", r["detail"], False), ("Speed", tim, False)]))
    else:
        log(f"  ❌ hifi.lu Checkout {site['name']}: {r['detail']}")
        notify(embed=embed("Checkout Failed", RED, site["name"], [("Grund", r["detail"], False), ("Speed", tim, False)]))
    if r.get("removed") and r["result"] not in ("ordered", "unknown"):   # nie von einer offenen Zahlungsseite weg navigieren
        h.readd(h._page(page_hint), r["removed"])
    return r
