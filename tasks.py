"""Task-Dateien (CSV) für priv.huncho – tasks/*.csv + profiles.csv.

tasks/<name>.csv  (Trennzeichen ; oder ,)
    task;produkt;menge;modus;limit;zahlung;versand;profil;email;passwort;intervall;aktiv
    PS5 Digital;https://www.bigbang.si/...-izdelek-5000009155/;3;an;750;predracun;post;max;;;8;ja
    menge  = max. Stück, die der Task in den Warenkorb legt (1–10)
    bestellungen = wie oft dieser Task das Produkt bestellen darf (Standard 1; live änderbar)
    precart = ja: Produkt beim Start (auch ausverkauft) in den Warenkorb legen und den Warenkorb überwachen;
              sobald Big Bang die Kasse freigibt, sofort auschecken
    gruppe = optional; Tasks mit gleicher Gruppe: sobald eines gecartet ist, werden die anderen nicht mehr gecartet
    email/passwort = Big-Bang-Login (leer = aus SETTINGS/.env). Pro Lauf nur EIN Konto.

profiles.csv  (Rechnungs- und optional Lieferadressen)
    profil;vorname;nachname;strasse;plz;ort;land;liefer_vorname;liefer_nachname;liefer_strasse;liefer_plz;liefer_ort;liefer_land;telefon
    max;Max;Mustermann;Musterstraße 1;12345;Musterstadt;DE;;;;;;;
    liefer_* leer = Lieferadresse aus dem Big-Bang-Konto
    Sonder-Profil "konto" = Rechnung = Lieferadresse aus dem Big-Bang-Konto
"""
import csv
import json
import re
from pathlib import Path

BASE = Path(__file__).parent
TASK_DIR = BASE / "tasks"
PROFILES = BASE / "profiles.csv"
HEADER = ["task", "produkt", "menge", "bestellungen", "modus", "precart", "limit", "zahlung", "versand", "profil", "proxy", "login", "gast_email", "email", "passwort",
          "intervall", "aktiv", "gruppe"]
PROFILE_HEADER = ["profil", "vorname", "nachname", "strasse", "plz", "ort", "land",
                  "liefer_vorname", "liefer_nachname", "liefer_strasse", "liefer_plz", "liefer_ort", "liefer_land", "telefon",
                  "email", "passwort", "zahlung"]   # email/passwort = Shop-Konto (z.B. hifi.lu), zahlung = visa/mastercard/amex/paypal

MODES = {"aus": "0", "off": "0", "0": "0", "manuell": "0", "dry": "dry", "test": "dry",
         "an": "1", "on": "1", "1": "1", "auto": "1"}
PAYMENTS = {"predracun": "2", "predračun": "2", "trr": "2", "vorkasse": "2", "2": "2", "karte": "3", "card": "3", "3": "3"}
SHIPPING = {"post": "9", "posta": "9", "pošta": "9", "9": "9", "abholung": "6", "prevzem": "6", "6": "6"}
COUNTRIES = {"de": "36", "deutschland": "36", "si": "3", "slowenien": "3", "slovenija": "3"}
YES = {"", "ja", "yes", "y", "1", "true", "x", "an"}


class TaskFileError(Exception):
    pass


def _read(path):
    raw = Path(path).read_bytes()
    if raw[:2] == b"PK":   # ZIP = von Numbers/Excel im eigenen Format gespeichert, kein CSV
        raise TaskFileError(f"{Path(path).name} wurde von Numbers/Excel im eigenen Format gespeichert – "
                            "in Numbers: Ablage → Exportieren → CSV (Trennzeichen Semikolon), dann ersetzen")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")   # Excel-CSV mit Windows-Kodierung
    try:
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=";,")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";"
    rows = list(csv.DictReader(text.splitlines(), dialect=dialect))
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in rows]


def ensure_profiles():
    """Legt profiles.csv beim ersten Start aus billing.json an (falls vorhanden)."""
    if PROFILES.exists():
        return
    rows = [["konto"] + [""] * (len(PROFILE_HEADER) - 1)]
    try:
        b = json.loads((BASE / "billing.json").read_text(encoding="utf-8"))
        land = {"36": "DE", "3": "SI"}.get(str(b.get("country_id")), "DE")
        rows.insert(0, [b.get("last_name", "profil").lower(), b.get("first_name", ""), b.get("last_name", ""),
                        b.get("address", ""), b.get("zipcode", ""), b.get("city", ""), land, "", "", "", "", "", "", "",
                        "", "", "visa"])
    except Exception:  # noqa: BLE001
        pass
    with open(PROFILES, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(PROFILE_HEADER)
        w.writerows(rows)


def load_profiles():
    ensure_profiles()
    out = {"konto": {"same": True}}
    for r in _read(PROFILES):
        name = r.get("profil", "").lower()
        if not name or name == "konto":
            continue
        prof = {"first_name": r.get("vorname", ""), "last_name": r.get("nachname", ""), "address": r.get("strasse", ""),
                "zipcode": r.get("plz", ""), "city": r.get("ort", ""),
                "country_id": COUNTRIES.get(r.get("land", "de").lower(), r.get("land", "36"))}
        if r.get("liefer_strasse"):
            prof["ship"] = {"first_name": r.get("liefer_vorname", ""), "last_name": r.get("liefer_nachname", ""),
                            "street": r.get("liefer_strasse", ""), "zipcode": r.get("liefer_plz", ""), "city": r.get("liefer_ort", ""),
                            "country": COUNTRIES.get(r.get("liefer_land", "si").lower(), "3"), "phone": r.get("telefon", "")}
        out[name] = prof
    return out


def list_files():
    TASK_DIR.mkdir(exist_ok=True)
    return sorted(p for p in TASK_DIR.glob("*.csv") if not p.name.startswith("_"))


def load(path):
    """CSV → Liste von Site-Dicts für monitor.py/autocart.py. Fehler in Zeilen werden als 'errors' zurückgegeben."""
    profiles = load_profiles()
    sites, errors = [], []
    accounts = set()
    for i, r in enumerate(_read(path), start=2):
        if not any(r.values()):
            continue
        name = r.get("task") or f"Task {i - 1}"
        if r.get("aktiv", "").lower() not in YES:
            continue
        prod = r.get("produkt", "")
        hifi = "hifi.lu" in prod or bool(re.fullmatch(r"B\d{6,}", prod.strip()))
        m = re.search(r"izdelek-(\d+)", prod)
        code = m.group(1) if m else (prod if re.fullmatch(r"\d{10}", prod) else "")
        if hifi:
            code = re.search(r"(B\d{6,})", prod).group(1) if re.search(r"(B\d{6,})", prod) else prod.strip()
        bb_id = prod if (not code and re.fullmatch(r"\d{5,9}", prod)) else ""
        if not (code or bb_id):
            errors.append(f"Zeile {i} ({name}): Produkt '{prod}' nicht erkannt")
            continue
        prof_name = (r.get("profil") or "konto").lower()
        if prof_name not in profiles:
            errors.append(f"Zeile {i} ({name}): Profil '{prof_name}' fehlt in profiles.csv")
            continue
        mode = MODES.get(r.get("modus", "aus").lower())
        if mode is None:
            errors.append(f"Zeile {i} ({name}): Modus '{r.get('modus')}' unbekannt (aus/dry/an)")
            continue
        try:
            limit = float((r.get("limit") or "750").replace("€", "").replace(",", "."))
            interval = max(4, int(float(r.get("intervall") or 8)))
            qty = min(10, max(1, int(float(r.get("menge") or 1))))
            ob = (r.get("bestellungen") or "1").strip().lower()
            orders = 99 if ob in ("0", "unbegrenzt", "unendlich", "∞", "x") else min(99, max(1, int(float(ob))))
        except ValueError:
            errors.append(f"Zeile {i} ({name}): Menge/Limit/Intervall ist keine Zahl")
            continue
        email, pw = r.get("email", ""), r.get("passwort", "")
        if email:
            accounts.add(email.lower())
        site = {"name": name, "url": prod if (m or hifi) else (f"https://www.bigbang.si/izdelek-{code}/" if code else "https://www.bigbang.si/"),
                "code": code, "shop": "hifi.lu (LU)" if hifi else "bigbang.si (SI)", "api": "hifi" if hifi else "bigbang",
                "auto_cart": True, "priority": True,
                "may_404": True, "enabled": True, "interval": interval, "max_total": limit, "mode": mode,
                "payment_id": PAYMENTS.get(r.get("zahlung", "predracun").lower(), "2"),
                "shipping_id": SHIPPING.get(r.get("versand", "post").lower(), "9"),
                "billing": profiles[prof_name], "profile": prof_name, "profil": prof_name,
                "proxy": (r.get("proxy") or "").strip(), "cart_group": f"task-{code or bb_id}",
                "login": (r.get("login") or "").strip().lower() not in ("0", "nein", "no", "false", "gast"),
                "gast_email": (r.get("gast_email") or "").strip(),
                "qty": qty, "max_orders": orders,
                "precart": (r.get("precart") or "").strip().lower() in ("ja", "yes", "1", "x", "an", "true")}
        grp = (r.get("gruppe") or "").strip()
        if grp:   # gleiche Gruppe = nur EINES dieser Produkte wird gecartet/bestellt (wer zuerst da ist)
            site["cart_group"], site["exclusive"] = f"grp-{grp.lower()}", True
        if email and pw:
            site["account"] = {"email": email, "password": pw}
        if bb_id:
            site["bb_id"] = bb_id
        sites.append(site)
    if len(accounts) > 1 and any(s.get("api") == "bigbang" for s in sites):
        errors.append("Mehrere Konten in einer Datei – pro Lauf geht nur EIN Big-Bang-Konto (gleiche email in allen Zeilen). "
                      "hifi.lu-Tasks dürfen dagegen verschiedene Konten haben (Spalte profil + proxy).")
        return [], errors
    return sites, errors


def account(sites):
    """Login-Daten aus den Task-Zeilen (erstes Vorkommen) oder None."""
    return next((s["account"] for s in sites if s.get("account")), None)


def write_template(path, rows):
    TASK_DIR.mkdir(exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(HEADER)
        w.writerows(rows)
