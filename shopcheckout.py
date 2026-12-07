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
import os
import re
import time
import urllib.parse
import tempfile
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
_ACTION_CACHE = Path(tempfile.gettempdir()) / "hifi_action_cache.json"
_ACTION_TTL = 6 * 3600   # nach 6 h lieber neu ernten (Build-Wechsel)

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
JS_FILL_ADDRESS = r"""([vals, land, overwrite]) => {
    // Alle Adressfelder in einem Rutsch – React-Value-Setter + input/change/blur, kein Feld-für-Feld-Roundtrip
    const set = (el, v) => {
        const d = Object.getOwnPropertyDescriptor(el.constructor.prototype, 'value');
        if (d && d.set) d.set.call(el, v); else el.value = v;
        el.dispatchEvent(new Event('input', {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
        el.dispatchEvent(new Event('blur', {bubbles: true}));
    };
    const done = [];
    const sel = document.querySelector('main select');
    if (sel && land) { sel.value = land; sel.dispatchEvent(new Event('change', {bubbles: true})); }
    for (const [n, v] of Object.entries(vals)) {
        if (!v) continue;
        const el = document.querySelector('[name="' + n + '"]');
        if (!el || (el.value && !overwrite)) continue;
        el.focus(); set(el, v); done.push(n);
    }
    return done; }"""

JS_FORM_ERRORS = r"""() => [...document.querySelectorAll('main p, main span, main div')]
    .filter(e => e.children.length === 0 && /nicht das richtige Format|Pflichtfeld|erforderlich|ungültig/i.test(e.innerText || ''))
    .map(e => e.innerText.trim()).slice(0, 3)"""

JS_ORDER_HOOK = r"""() => {
    if (window.__hfHook) return true; window.__hfHook = true; window.__payRedirect = null; window.__orderStatus = null;
    const of = window.fetch;
    window.fetch = async function (i, o) {
        const r = await of.apply(this, arguments);
        try {
            const h = o && o.headers ? (o.headers instanceof Headers ? Object.fromEntries(o.headers) : o.headers) : {};
            if (h['Next-Action'] || h['next-action']) {
                r.clone().text().then(t => {
                    const ok = u => !!u && !/\.(svg|png|jpe?g|gif|webp)(\?|$)/i.test(u);
                    const m = t.match(/"(?:saferpay|worldline|multisafepay|buyway|almapay)RedirectUrl":"(https?:[^"]+)"/);
                    if (m && ok(m[1])) window.__payRedirect = m[1].replace(/\u0026/g, '&');
                    const st = t.match(/"status":"(ACCEPTED|UNCERTAIN|REJECTED|REDIRECT)"/);
                    if (st) { window.__orderStatus = st[1]; window.__orderResp = t.slice(0, 4000); }
                    if (!m) {   // PayPal: nur echte paypal-Domain, keine Label-Grafiken
                        const pp = t.match(/"(?:ecommerceFormUrl|[a-zA-Z]*[Uu]rl)":"(https:\/\/[^"]*paypal\.com[^"]*)"/);
                        if (pp && ok(pp[1])) window.__payRedirect = pp[1].replace(/\u0026/g, '&');
                    }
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
        self._actions = {}          # Server-Action-Hashes (Build-abhängig, pro Lauf gecached)

    # ---------- Hilfen
    def _page(self, hint=None):
        if hint is not None and not hint.is_closed():
            return hint
        ctx = self.get_ctx()
        return ctx.pages[0] if ctx.pages else ctx.new_page()

    def _wait_text(self, page, patterns, timeout=8.0):
        """Wartet, bis einer der Texte (Regex) auf der Seite steht. Rückgabe: Index oder -1.
        Läuft als wait_for_function im Browser: ein Roundtrip statt N."""
        js = ("(pats) => { const t = document.body ? document.body.innerText : '';"
              " for (let i = 0; i < pats.length; i++) if (new RegExp(pats[i], 'i').test(t)) return i; return -1; }")
        try:
            return page.wait_for_function(js, arg=patterns, timeout=timeout * 1000).json_value()
        except Exception:  # noqa: BLE001
            return -1

    def _wait_url(self, page, part, timeout=12.0):
        try:
            page.wait_for_url(f"**{part}**", timeout=timeout * 1000)
            return True
        except Exception:  # noqa: BLE001
            return part in (page.url or "")

    def _goto(self, page, url, timeout=30000):
        """Schneller Seitenaufbau: nur 'commit' abwarten – den Rest erledigen die Selektoren danach.
        Spart pro Schritt 1–3 s gegenüber 'domcontentloaded' auf den 1-MB-Seiten."""
        page.goto(url, wait_until="commit", timeout=timeout)

    def _consent(self, page):
        """Cookie-Banner (TrustCommander) wegklicken – sonst blockiert #privacy-overlay jeden Klick.
        Einmal pro Profil nötig, danach ist das Einverständnis als Cookie gespeichert."""
        try:
            if not page.evaluate("() => { const o = document.querySelector('#privacy-overlay');"
                                       " return !!o && getComputedStyle(o).display !== 'none'; }"):
                return
        except Exception:  # noqa: BLE001
            return
        for sel in ("#tc-privacy-wrapper button:has-text('Alle Cookies akzeptieren')",
                    "#tc-privacy-wrapper button:has-text('Akzeptieren')",
                    "button:has-text('Alle Cookies akzeptieren')"):
            try:
                b = page.locator(sel).first
                if b.is_visible(timeout=800):
                    b.click(timeout=2500)
                    self.log("    [hifi] Cookie-Banner akzeptiert")
                    break
            except Exception:  # noqa: BLE001
                continue
        try:   # Overlay + Werbe-Popup in jedem Fall aus dem Weg räumen
            page.evaluate("() => { const o = document.querySelector('#privacy-overlay');"
                          " if (o) { o.style.pointerEvents = 'none'; o.style.display = 'none'; }"
                          " document.querySelectorAll('[id^=wisepops-root]').forEach(e => e.remove()); }")
        except Exception:  # noqa: BLE001
            pass

    def _maintenance(self, page):
        """hifi.lu zeigt bei Updates eine Wartungsseite – die ist kein Ausverkauf und kein Fehler."""
        try:
            return bool(page.evaluate(
                "() => /temporarily unavailable|vorübergehend nicht verfügbar|temporairement indisponible/i"
                ".test(document.body ? document.body.innerText : '')"))
        except Exception:  # noqa: BLE001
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
                self._goto(page, HIFI + "/de/")
            try:
                return page.wait_for_function(JS_HEADER_LOGIN, timeout=6000).json_value()
            except Exception:  # noqa: BLE001
                return None
        except Exception:  # noqa: BLE001
            pass
        return None

    def _csrf_token(self, page, tries=25):
        """_csrf aus dem Login-Formular pollen (100 ms). Rückgabe: (token, letzter Fehler)."""
        js = ("() => { const i = document.querySelector(\"form[action*='authorizationserver/login']"
              " input[name=_csrf]\"); return i ? i.value : ''; }")
        last = ""
        for _ in range(tries):
            try:
                tok = page.evaluate(js)
                last = ""
            except Exception as e:  # noqa: BLE001
                tok, last = "", str(e).splitlines()[0][:80]
            if tok:
                return tok, ""
            page.wait_for_timeout(100)
        return "", last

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
            self._goto(page, HIFI + "/de/anmeldung")
            # _csrf aus dem SSR-Formular holen (wird nach Hydration gesetzt) – dann direkt gegen die API posten:
            # kein Cookie-Overlay, kein React-Fill, kein Klick-Retry. ~3 s statt ~28 s.
            # Achtung: liegt ein offener OAuth-Flow in den Cookies (oauth_code_verifier/checkout_auth), rendert
            # der Shop das Token NICHT. Dann Cookies wegwerfen und neu laden – der Token kommt dann in ~1,5 s.
            tok, last_exc = self._csrf_token(page)
            if not tok:
                for c in self.get_ctx().cookies():
                    if c["name"] in ("oauth_code_verifier", "oauth_callback_url", "oauth_pkce_expires_at", "checkout_auth"):
                        try:
                            self.get_ctx().clear_cookies(name=c["name"])
                        except Exception:  # noqa: BLE001
                            pass
                self._goto(page, HIFI + "/de/anmeldung")
                tok, last_exc = self._csrf_token(page)
            if not tok:
                self.log(f"  🔑 hifi.lu: kein _csrf-Token ({(page.url or '')[:60]} · {last_exc})")
                return False
            r = self.get_ctx().request.post(
                "https://api.hifi.lu/authorizationserver/login",
                form={"_csrf": tok, "username": email, "password": pw},
                max_redirects=10, timeout=25000)
            final = r.url or ""
            if r.status == 403:   # Token abgelaufen/ungültig → einmal mit frischem Token
                tok, _ = self._csrf_token(page, tries=25)
                if tok:
                    r = self.get_ctx().request.post(
                        "https://api.hifi.lu/authorizationserver/login",
                        form={"_csrf": tok, "username": email, "password": pw},
                        max_redirects=10, timeout=25000)
                    final = r.url or ""
            if "error=" in final or r.status >= 400:
                self.log(f"  🔑 hifi.lu: Login abgelehnt ({final.split('?')[-1][:40]}) – E-Mail/Passwort in profiles.csv prüfen")
                return False
            self._goto(page, HIFI + "/de/")
            for _ in range(10):   # Session verifizieren
                if self.is_logged_in(page):
                    self.log("  🔑 hifi.lu: Auto-Login ✅")
                    return True
                page.wait_for_timeout(300)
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
            self._goto(page, HIFI + "/de/anmeldung")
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

    # ---------- Server-Action-Schnellweg (Warenkorb ohne Seitenwechsel)
    def _scan_actions(self, page):
        """Alle Server-Action-Hashes in einem Durchgang aus den Client-Bundles lesen (Build-Hash ändert sich pro Deployment).
        Die Chunks werden parallel im Browser geholt – sequenzielles evaluate() kostete 2–3 s pro Task."""
        if self._actions:
            return
        try:   # Hashes sind build-abhängig, aber über Tasks/Läufe gleich – Disk-Cache spart das JS-Ernten
            c = json.loads(_ACTION_CACHE.read_text())
            if time.time() - c.get("ts", 0) < _ACTION_TTL and c.get("actions"):
                self._actions = dict(c["actions"])
                return
        except Exception:  # noqa: BLE001
            pass
        try:
            page.wait_for_function("() => !!document.querySelector('script[src*=\"/_next/static/\"]')", timeout=6000)
        except Exception:  # noqa: BLE001
            pass
        try:
            srcs = re.findall(r'src="(/_next/static/[^"]+\.js)"', page.content())[:80]
            if srcs:
                pairs = page.evaluate("""async (urls) => {
                    const out = [];
                    await Promise.all(urls.map(async u => {
                        try { out.push(await (await fetch(u)).text()); } catch (e) {}
                    }));
                    return out;
                }""", srcs)
                for js in pairs or []:
                    for m in re.finditer(r'createServerReference\)\("([0-9a-f]{20,})"[^)]*?"([A-Za-z]+)"', js):
                        self._actions.setdefault(m.group(2), m.group(1))
        except Exception as e:  # noqa: BLE001
            self.log(f"    [hifi] Action-Hashes nicht lesbar: {str(e).splitlines()[0][:80]}")
        if self._actions:
            try:
                _ACTION_CACHE.write_text(json.dumps({"ts": time.time(), "actions": self._actions}))
            except Exception:  # noqa: BLE001
                pass
            self.log(f"    [hifi] {len(self._actions)} Server-Actions gefunden")

    def _action_hash(self, page, name="addProductToCart"):
        self._scan_actions(page)
        return self._actions.get(name)

    def _router_tree(self, page):
        """Next-Router-State-Tree für die offene Produktseite bauen – die Action verwirft den POST sonst."""
        try:
            parts = [p for p in urllib.parse.urlparse(page.url or "").path.split("/") if p]
        except Exception:  # noqa: BLE001
            return None
        if len(parts) < 3 or parts[1] != "p":
            return None
        locale, slug = parts[0], parts[2]

        def node(seg, child):
            return [seg, {"children": child}, None, None, 0]

        tree = ["", {"children": [["locale", locale, "d", None],
                                   node("(site)", node("(product-detail)", node("p", [
                                       ["id", slug, "d", None], node("__PAGE__", {})])))]},
                None, None, 16]
        return urllib.parse.quote(json.dumps(tree), safe="")

    def _cart_via_action(self, page, site, t0):
        """Produkt per Server-Action in den Warenkorb legen – ein einziger POST für die ganze Menge.
        addMultipleProductsToCart nimmt ein Array von Produktcodes; jeder Eintrag = 1 Stück.
        Body/Header sind aus dem echten Button-Request abgeleitet (Router-Tree ist Pflicht)."""
        if os.getenv("HIFI_ACTION_CART", "1") == "0":
            return False
        h = self._action_hash(page, "addMultipleProductsToCart")
        tree = self._router_tree(page)
        if not h or not tree:
            return False
        code, qty = str(site["code"]), max(1, int(site.get("qty") or 1))
        url = (page.url or "").split("?")[0]
        try:
            r = page.request.post(url, data=json.dumps([[code] * qty]), timeout=12000, headers={
                "Next-Action": h, "Content-Type": "text/plain;charset=UTF-8",
                "Accept": "text/x-component", "Next-Router-State-Tree": tree})
            txt = r.text()
        except Exception as e:  # noqa: BLE001
            self.log(f"    [hifi] Action-POST fehlgeschlagen: {str(e).splitlines()[0][:70]}")
            return False
        if r.status >= 400 or '"errors"' in txt[:600]:
            if r.status >= 400:   # Hash wahrscheinlich veraltet (neuer Build) → Cache verwerfen
                self._actions.pop(name, None)
                try:
                    _ACTION_CACHE.unlink()
                except OSError:
                    pass
            self.log(f"    [hifi] Action-POST HTTP {r.status} – Fallback auf Klick")
            return False
        self.log(f"    [hifi +{time.time() - t0:4.1f}s] Im Warenkorb ✅ (Server-Action, {qty}× in 1 POST)")
        return True

    # ---------- Warenkorb
    def _fast_cart(self, page, site, t0):
        """Direkt von der Warenkorb-Seite per Server-Action adden – spart die schwere Produktseite (~4 s).
        True = verifiziert im Warenkorb. Nach einem POST, der nicht verifizierbar war, cart_clean=False setzen
        (der Fallback add_to_cart + prepare_cart gleicht die Menge dann wieder glatt)."""
        if os.getenv("HIFI_ACTION_CART", "1") == "0":
            return False
        self._goto(page, HIFI_CART)
        self._consent(page)
        info = self._cart_rows(page)
        code, want = str(site["code"]), max(1, int(site.get("qty") or 1))
        mine = next((r for r in info["rows"] if r["code"] == code), None)
        if mine and mine["qty"] == want:
            return True   # schon drin, genau richtig
        need = want - (mine["qty"] if mine else 0)
        if need <= 0:
            return False
        if not self._cart_action(page, "addMultipleProductsToCart", [[code] * need], self._cart_tree(page)):
            return False
        self._goto(page, HIFI_CART)   # Action antwortet ohne DOM-Update → neu laden
        info = self._cart_rows(page)
        mine = next((r for r in info["rows"] if r["code"] == code), None)
        if mine and mine["qty"] == want:
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Im Warenkorb ✅ (Server-Action, {want}× in 1 POST, ohne Produktseite)")
            return True
        self.cart_clean = False   # unsicher → prepare_cart gleicht aus
        return False

    def add_to_cart(self, page, site, t0):
        if site["code"] not in (page.url or "") :
            self._goto(page, site["url"])
        self._consent(page)
        btn = page.locator("main button:has-text('Jetzt kaufen')").first
        try:
            btn.wait_for(state="visible", timeout=8000)
        except Exception:  # noqa: BLE001
            if self._maintenance(page):
                return False, "Shop in Wartung"
            raise
        if self._cart_via_action(page, site, t0):   # ein POST statt Klick + Warten
            return True, "hinzugefügt"
        btn.click(timeout=5000)
        i = self._wait_text(page, [r"erfolgreich hinzugef", r"Unzureichender Lagerbestand|Hoppla|nicht verfügbar"], 8)
        if i == 0:
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Im Warenkorb ✅")
            return True, "hinzugefügt"
        why = "Shop meldet: unzureichender Lagerbestand" if i == 1 else "keine Bestätigung nach 'Jetzt kaufen'"
        self.log(f"    [hifi +{time.time() - t0:4.1f}s] Carten ❌ {why}")
        return False, why

    def _cart_tree(self, page):
        """Router-Tree der Warenkorb-Seite (die Action verwirft den POST sonst)."""
        try:
            locale = [p for p in urllib.parse.urlparse(page.url or "").path.split("/") if p][0]
        except Exception:  # noqa: BLE001
            locale = "de"

        def node(seg, child, n=0):
            return [seg, {"children": child}, None, None, n]

        tree = ["", {"children": [["locale", locale, "d", None],
                                   node("(site)", node("cart", node("__PAGE__", {}), 4), 8)]}, None, None, 24]
        return urllib.parse.quote(json.dumps(tree), safe="")

    def _cart_action(self, page, name, body, tree):
        """Eine Next.js-Server-Action der Warenkorb-Seite aufrufen (ein POST, kein Klick)."""
        if os.getenv("HIFI_ACTION_CART", "1") == "0":
            return False
        h = self._action_hash(page, name)
        if not h or not tree:
            return False
        try:
            r = page.request.post(HIFI_CART, data=json.dumps(body), timeout=10000, headers={
                "Next-Action": h, "Content-Type": "text/plain;charset=UTF-8",
                "Accept": "text/x-component", "Next-Router-State-Tree": tree})
            txt = r.text()
        except Exception as e:  # noqa: BLE001
            self.log(f"    [hifi] {name} fehlgeschlagen: {str(e).splitlines()[0][:70]}")
            return False
        return r.status < 400 and '"errors"' not in txt[:400]

    def _remove_via_action(self, page, code):
        return self._cart_action(page, "removeProductFromCart", [{"productCode": str(code)}], self._cart_tree(page))

    def _qty_via_action(self, page, code, times):
        """Menge erhöhen: addMultipleProductsToCart mit dem Code-Array – ein POST für alle Stücke."""
        times = max(0, int(times))
        if not times:
            return True
        return self._cart_action(page, "addMultipleProductsToCart", [[str(code)] * times], self._cart_tree(page))

    def _cart_rows(self, page, tries=20):
        """Warenkorb-Zeilen abwarten – die Seite hydratisiert nach 'commit' noch, 'leer' steht kurz zu früh da."""
        info = {"rows": [], "total": None, "empty": False}
        for _ in range(tries):
            try:
                info = page.evaluate(JS_CART)
            except Exception:  # noqa: BLE001
                info = {"rows": [], "total": None, "empty": False}
            if info["rows"]:
                return info
            if info.get("empty"):
                page.wait_for_timeout(400)
                try:
                    again = page.evaluate(JS_CART)
                except Exception:  # noqa: BLE001
                    again = info
                if again["rows"] or again.get("empty"):
                    return again
            page.wait_for_timeout(300)
        return info

    def prepare_cart(self, page, site, t0):
        """Warenkorb: fremde Artikel raus (werden gemerkt und später wieder reingelegt), Menge setzen.
        Rückgabe (ok, info, removed[], total)."""
        self._goto(page, HIFI_CART)
        self._consent(page)
        removed = []
        info = self._cart_rows(page)
        code, want = str(site["code"]), max(1, int(site.get("qty") or 1))
        foreign = [r for r in info["rows"] if r["code"] and r["code"] != code]
        if foreign:
            via_action = True
            for r in foreign:
                if self._remove_via_action(page, r["code"]):
                    removed.append(r)
                elif page.evaluate(JS_CART_CLICK, [r["code"], "Entfernen"]):
                    removed.append(r)
                    via_action = False
                    page.wait_for_timeout(500)
            if removed:
                self.log(f"    [hifi +{time.time() - t0:4.1f}s] Fremde Artikel kurz entfernt: " + ", ".join(r["name"] or r["code"] for r in removed))
            if via_action:   # Action antwortet ohne DOM-Update → Warenkorb neu laden
                self._goto(page, HIFI_CART)
                info = self._cart_rows(page)
        for _ in range(12):   # Menge angleichen
            info = page.evaluate(JS_CART)
            mine = next((r for r in info["rows"] if r["code"] == code), None)
            if not mine:
                # Server-Action hat nicht gegriffen → einmal klassisch über den Button nachlegen
                self.log(f"    [hifi +{time.time() - t0:4.1f}s] Artikel fehlt im Warenkorb – lege per Klick nach")
                try:
                    self._goto(page, site["url"])
                    page.locator("main button:has-text('Jetzt kaufen')").first.click(timeout=8000)
                    self._wait_text(page, [r"erfolgreich hinzugef", r"Lagerbestand|Hoppla"], 8)
                    self._goto(page, HIFI_CART)
                    info = self._cart_rows(page)
                except Exception:  # noqa: BLE001
                    pass
                mine = next((r for r in info["rows"] if r["code"] == code), None)
            if not mine:
                return False, "Produkt nicht im Warenkorb", removed, None
            if mine["qty"] == want:
                break
            if mine["qty"] < want and self._qty_via_action(page, code, want - mine["qty"]):
                self._goto(page, HIFI_CART)   # Action ohne DOM-Update → neu laden
                info = self._cart_rows(page)
            else:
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
                self._goto(page, HIFI + r["href"] if r["href"].startswith("/") else r["href"])
                for _ in range(max(1, int(r.get("qty") or 1))):
                    page.locator("main button:has-text('Jetzt kaufen')").first.click(timeout=6000)
                    self._wait_text(page, [r"erfolgreich hinzugef", r"Lagerbestand|Hoppla"], 6)
                self.log(f"  ↩️ hifi.lu: {r['name'] or r['code']} wieder in den Warenkorb gelegt")
            except Exception as e:  # noqa: BLE001
                self.log(f"  ↩️ hifi.lu: {r['name'] or r['code']} konnte nicht zurückgelegt werden ({str(e).splitlines()[0][:60]})")

    def remove(self, page, code):
        try:
            self._goto(page, HIFI_CART)
            self._cart_rows(page, tries=12)
            if self._remove_via_action(page, code):
                self._goto(page, HIFI_CART)   # Action antwortet ohne DOM-Update → prüfen
                rows = self._cart_rows(page, tries=12)["rows"]
                return not any(r["code"] == str(code) for r in rows)
            if page.evaluate(JS_CART_CLICK, [str(code), "Entfernen"]):
                page.wait_for_timeout(600)
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    # ---------- Checkout-Schritte
    def _fill_address(self, page, prof, t0):
        """Nur falls das Konto keine Adresse hat: Felder aus profiles.csv (Rechnung = Lieferung).
        Erst alles in einem Rutsch (JS_FILL_ADDRESS), nur bei Problemen Feld-für-Feld nachfassen."""
        vals = page.evaluate("""() => Object.fromEntries(['firstName','lastName','deliveryStreet','deliveryStreetNumber',
            'deliveryFormattedLocation','phone'].map(n => [n, (document.querySelector('[name="' + n + '"]') || {}).value || '']))""")
        if all(vals.get(k) for k in ("firstName", "lastName", "deliveryStreet", "deliveryFormattedLocation")) \
                and not self._submit_disabled(page):
            return True
        street = prof.get("strasse", "")
        m = re.match(r"^(.*?)[\s,]+(\d+\s*[a-zA-Z]?)$", street)
        st, nr = (m.group(1), m.group(2)) if m else (street, prof.get("hausnummer", ""))
        land = (prof.get("land") or "DE").upper()
        plz, ort = (prof.get("plz") or "").strip(), (prof.get("ort") or "").strip()
        if land == "LU":   # hifi.lu verlangt "L-1234 - Ort"
            plz = plz if plz.upper().startswith("L-") else f"L-{plz}"
        loc = f"{plz} - {ort}".strip(" -")
        self.log(f"    [hifi +{time.time() - t0:4.1f}s] Adresse aus profiles.csv eintragen")
        filled = page.evaluate(JS_FILL_ADDRESS, [{"firstName": prof.get("vorname"), "lastName": prof.get("nachname"),
                                                 "deliveryStreetNumber": nr, "phone": prof.get("telefon"),
                                                 "deliveryStreet": st, "deliveryFormattedLocation": loc}, land, True])
        if filled:
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] gesetzt: " + ", ".join(filled))
        err = page.evaluate(JS_FORM_ERRORS)
        # Autocomplete-Felder (Straße/Ort) prüfen: wenn leer, Fehler oder Submit blockiert → echt tippen und mit Escape bestätigen
        for _ in range(3):
            if err or self._submit_disabled(page) or not page.evaluate("() => (document.querySelector('[name=deliveryFormattedLocation]') || {}).value"):
                for name, v in (("firstName", prof.get("vorname")), ("lastName", prof.get("nachname")),
                                ("deliveryStreetNumber", nr), ("phone", prof.get("telefon")),
                                ("deliveryStreet", st), ("deliveryFormattedLocation", loc)):
                    if not v:
                        continue
                    try:
                        f = page.locator(f"[name='{name}']").first
                        f.fill(v)
                        f.press("Escape")
                    except Exception:  # noqa: BLE001
                        pass
                page.wait_for_timeout(400)
                err = page.evaluate(JS_FORM_ERRORS)
            if not self._submit_disabled(page):
                break
            page.wait_for_timeout(400)
        if err:
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Adresse: Shop meldet: " + " | ".join(err))
        if not prof.get("telefon"):
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] ⚠️ telefon fehlt in profiles.csv")
        return not err

    def _submit_disabled(self, page):
        """True, wenn der 'Weiter'-Button (noch) gesperrt ist – Signal für unvollständige/ungültige Adresse."""
        try:
            return bool(page.evaluate("""() => { const b = [...document.querySelectorAll('main button')]
                .find(b => /Weiter/.test(b.innerText || '')); return b ? b.disabled : true; }"""))
        except Exception:  # noqa: BLE001
            return True

    def _submit(self, page, label, url_part, t0):
        """'Weiter'-Button drücken: erst auf Freischaltung warten (React validiert asynchron),
        dann klicken, bei Hängern force. Gibt True zurück, sobald die Ziel-URL erreicht ist."""
        btn = page.locator(f"main button[type=submit]:has-text('{label}')").first
        try:
            btn.wait_for(state="visible", timeout=6000)
            for _ in range(40):   # bis 8 s auf enabled warten
                if not btn.is_disabled():
                    break
                page.wait_for_timeout(200)
            btn.click(timeout=4000)
        except Exception as e:  # noqa: BLE001
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] '{label}' normal nicht klickbar ({str(e).splitlines()[0][:50]}) – force")
            try:
                btn.click(timeout=4000, force=True)
            except Exception as e2:  # noqa: BLE001
                self.log(f"    [hifi +{time.time() - t0:4.1f}s] '{label}' force fehlgeschlagen: {str(e2).splitlines()[0][:50]}")
                return False
        return self._wait_url(page, url_part, 12)

    def _guest_login(self, page, prof, email=""):
        """Gast-Checkout ohne Konto: 'oder als Gast bestellen' → E-Mail → Weiter.
        Der Shop zeigt die Gast-Option auf der Anmelde-Seite, auf die /bestellen/lieferadresse umleitet.
        Ist die Gast-Session schon da (zweiter Task im selben Kontext), fehlt der Button – dann direkt weiter."""
        email = email or prof.get("email") or f"gast{int(time.time())}@example.com"
        try:
            btn = page.locator("main button:has-text('als Gast')").first
            btn.wait_for(state="visible", timeout=6000)
            # Button ist erst nach der Hydration scharf – Klick ggf. wiederholen, bis das Feld da ist
            for _ in range(6):
                try:
                    btn.click(timeout=4000)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    page.wait_for_selector("[name=guestEmail]", state="visible", timeout=1500)
                    break
                except Exception:  # noqa: BLE001
                    page.wait_for_timeout(300)
            page.fill("[name=guestEmail]", email, timeout=6000)
            page.locator("main button:has-text('Weiter')").first.click(timeout=6000)
        except Exception as e:  # noqa: BLE001
            # Kein Gast-Button (Session schon da) und Adressformular offen → alles gut
            if page.evaluate("() => !!document.querySelector(\"[name='firstName']\")"):
                return True
            self.log(f"    [hifi] Gast-Checkout: {str(e).splitlines()[0][:70]}")
            return False
        if self._wait_url(page, "/bestellen/lieferadresse", 12):
            self.log(f"    [hifi] Gast-Checkout als {email} ✅")
            page.wait_for_timeout(600)   # Hydration des Adressformulars abwarten
            return True
        return False

    def checkout(self, site, prof, mode, page_hint=None, warm=False):
        """Kompletter Ablauf. Rückgabe dict: result ∈ ordered|dry|blocked|failed|soldout, detail, timings."""
        page = self._page(page_hint)
        t0 = time.time()
        name = site.get("name", site["code"])
        limit = float(site.get("max_total") or 0)
        pay = PAY_LABELS.get((site.get("zahlung") or prof.get("zahlung") or "visa").lower().replace(" ", ""), "Visa")
        res = {"result": "failed", "detail": "", "removed": []}
        guest = site.get("login") is False
        try:
            if not guest and self.logged is not True:
                if self.ensure_login(page, prof):
                    pass
                elif site.get("gast_fallback", True):
                    # Konto unbekannt/Passwort falsch → als Gast weiter (Bestellung geht trotzdem durch)
                    self.log("    [hifi] Login fehlgeschlagen → weiter als Gast")
                    guest = True
                else:
                    res["detail"] = "nicht eingeloggt"
                    return res
            if self._fast_cart(page, site, t0):
                ok, why = True, "hinzugefügt"
            else:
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
            self._goto(page, HIFI_ADDRESS)
            # Der Shop entscheidet erst nach der Hydration: Adressformular ODER Umleitung auf /anmeldung.
            # Beides abwarten (max. 10 s) – sonst laufen wir in die Umleitung hinein.
            state = ""
            for _ in range(100):
                u = page.url or ""
                if "anmeld" in u or "/login" in u:
                    state = "login"
                    break
                try:
                    if page.evaluate("() => !!document.querySelector(\"[name='firstName']\")"):
                        state = "address"
                        break
                except Exception:  # noqa: BLE001
                    pass
                page.wait_for_timeout(100)
            if state == "login" and guest:
                if not self._guest_login(page, prof, site.get("gast_email") or ""):
                    res["detail"] = "Gast-Checkout nicht möglich"
                    res["shot"] = self._shot(page, "gast")
                    return res
                state = "address"
            if state == "login":
                self.logged = False
                res["detail"] = "Checkout verlangt Login"
                return res
            try:
                page.wait_for_selector("[name='firstName']", state="attached", timeout=10000)
            except Exception:  # noqa: BLE001
                if self._maintenance(page):
                    res["detail"] = "Shop in Wartung"
                    return res
                res["detail"] = "Lieferadresse lädt nicht"
                res["shot"] = self._shot(page, "adresse")
                return res
            if not self._fill_address(page, prof, t0):
                res["detail"] = "Adresse vom Shop nicht akzeptiert (profiles.csv prüfen)"
                res["shot"] = self._shot(page, "adresse")
                return res
            if not self._submit(page, "Weiter", "/versandart", t0):
                try:
                    self.log("    [hifi] Adress-Diagnose: " + page.evaluate("""() => {
                        const v = Object.fromEntries(['firstName','lastName','deliveryStreet','deliveryStreetNumber',
                            'deliveryFormattedLocation','phone'].map(n => [n, (document.querySelector('[name="' + n + '"]') || {}).value || '']));
                        const b = [...document.querySelectorAll('main button')].find(b => /Weiter/.test(b.innerText || ''));
                        const errs = [...document.querySelectorAll('main [aria-invalid=true], main [class*=error]')]
                            .map(e => (e.innerText || '').trim()).filter(Boolean).slice(0, 3);
                        return JSON.stringify({url: location.pathname, dis: b ? b.disabled : 'keinBtn', v, errs}); }"""))
                except Exception:  # noqa: BLE001
                    pass
                res["detail"] = "Adresse nicht angenommen (bleibt auf Lieferadresse)"
                res["shot"] = self._shot(page, "adresse")
                return res
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Adresse ✅ → Versand")
            day = ""
            try:   # Versand + Liefertag + Weiter komplett im Browser abwickeln (ein Roundtrip)
                day = page.wait_for_function(
                    f"() => {{ const r = ({JS_SHIPPING})(); return r.step === 'next' ? (r.day || ' ') : false; }}",
                    timeout=12000).json_value() or ""
            except Exception:  # noqa: BLE001
                pass
            if not self._wait_url(page, "/zahlung", 12):
                res["detail"] = "Versandschritt hängt (kein Liefertag wählbar?)"
                res["shot"] = self._shot(page, "versand")
                return res
            self.log(f"    [hifi +{time.time() - t0:4.1f}s] Versand DPD, Liefertag {day or '–'} ✅ → Zahlung")
            # Zahlart + AGB + 'Bezahlen' aktiv abwarten: Seite rendert asynchron, JS_PAYMENT ist idempotent
            pr = {}
            for _ in range(60):
                try:
                    pr = page.evaluate(JS_PAYMENT, pay)
                except Exception:  # noqa: BLE001  (Navigation/Context-Wechsel)
                    pr = {}
                if pr.get("ok") and pr.get("selected") and pr.get("payReady") \
                        and pr.get("terms") in (True, "geklickt"):
                    break
                page.wait_for_timeout(250)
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
                if early and not re.search(r"\.(svg|png|jpe?g|gif|webp)(\?|$)", early, re.I):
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
    """Ein HifiCheckout je Kontext-Geber (Monitor-Thread bzw. Backend-Worker) – Login-/Warenkorb-Zustand
    bleibt so pro Account getrennt, statt global geteilt zu werden."""
    key = id(getattr(get_ctx, "__self__", None) or get_ctx)
    h = _hifi.get(key)
    if h is None:
        h = _hifi[key] = HifiCheckout(get_ctx, log, notify)
    return h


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
