# Big Bang Bot (bigbang.si)

Eigener Bot nur für Big Bang: Restock-Monitor + Auto-Cart + Checkout (Rechnung, Post, Zahlung Po predračunu)
und optional automatisches Bestellen ("Oddaj naročilo").

## priv.huncho (CLI, empfohlen)
App mit Icon fürs Dock: einmal `./install-app.sh`, dann die App ins Dock ziehen.

### Ablauf
1. **SETTINGS → BIG BANG LOGIN**: E-Mail + Passwort eintragen (nur lokal in .env) → Auto-Login AN
2. **BIGBANG → TASKS WÄHLEN** → Datei aus `tasks/` (z. B. `drop_ps5.csv` oder `test_checkout.csv`) → Vorschau → **▶ START**
3. Task-Ansicht läuft. Auto-Login passiert selbst; klappt er nicht: im Cart-Fenster einloggen, dann `L`.

### Task-Dateien (tasks/*.csv, mit Numbers/Excel bearbeitbar)
| Spalte | Werte |
|---|---|
| task | Name (frei) |
| produkt | Big-Bang-Link, Artikelnr (10-stellig) oder Produkt-ID |
| menge | max. Stück, die der Task in den Warenkorb legt (1–10); ist weniger da, nimmt er so viele wie gehen |
| modus | `aus` (bis Bestellübersicht) · `dry` (prüfen, nicht bestellen) · `an` (bestellt automatisch) |
| limit | max. Gesamtsumme inkl. Versand in € (bei menge 3 also für 3 Stück) |
| zahlung | `predracun` (Vorkasse/TRR) · `karte` (dann nie Auto-Bestellung) |
| versand | `post` · `abholung` |
| profil | Name aus `profiles.csv` (Rechnungsadresse) oder `konto` (= Lieferadresse aus dem Konto) |
| email / passwort | Big-Bang-Login (leer = aus SETTINGS). Pro Datei nur ein Konto |
| intervall | Sekunden zwischen Checks (min. 4) |
| aktiv | `ja` / `nein` |

`profiles.csv` wird beim ersten Start aus billing.json erzeugt (SETTINGS → RECHNUNGS-PROFILE BEARBEITEN).
Neue Datei: BIGBANG → NEUE TASK-DATEI · Task hinzufügen: in der Vorschau `+ TASK HINZUFÜGEN` · löschen: `D`.

## Start im klassischen Terminal
    cd ~/Documents/bigbang-bot
    caffeinate -i ./run.sh

1. **Start-Menü** (Pfeiltasten ↑/↓, Enter):
   - `AUS` – Bot geht bis zur Bestellübersicht, du klickst "Oddaj naročilo"
   - `DRY` – alles wird geprüft, Klick nur geloggt (Test)
   - `AN`  – Bot klickt "Oddaj naročilo" automatisch
   Bei DRY/AN danach Produkte wählen (Leertaste = an/aus, Enter). Vorauswahl kommt aus der `.env`.
   Menü überspringen: `./run.sh --no-menu` oder `BB_MENU=0` in der .env.
2. Cart-Fenster öffnet sich → bei Big Bang einloggen → im Terminal Enter.

## Auto-Bestellen fest einstellen (.env)
    BB_AUTO_SUBMIT=1                              # 0 / dry / 1
    BB_AUTO_SUBMIT_PRODUCTS=5000009155,5000085334 # PS5 Digital, PS5 E-Chassis+DualSense
    BB_MAX_TOTAL=750                              # Limit inkl. Versand
    BB_PAYMENT_ID=2                               # 2 = Po predračunu (TRR)

Der Bot klickt nur, wenn: nur dieses Produkt (Menge 1) im Warenkorb, Zahlung Po predračunu, Versand Post,
Summe ≤ Limit, Produkt noch nicht bestellt (submitted.json). Sonst Discord "⛔ gestoppt" und du klickst selbst.
Nochmal bestellen erlauben: Eintrag aus submitted.json löschen.

## Discord / Terminal
| Befehl | Wirkung |
|---|---|
| `!cart <link \| artikelnr \| id>` | carten + Checkout bis Übersicht |
| `!checkout <link \| artikelnr \| id>` | carten + Checkout + **bestellen** (nur wenn Auto-Bestellen AN, sonst bis Übersicht) |
| `./quick.sh <…>` / `./checkout.sh <…>` | dasselbe aus dem Terminal |

Artikelnummer = 10-stellig aus dem Link (`…izdelek-5000009155`), Produkt-ID = Big-Bang-intern (z. B. `2530422`).
Bekannte Nummern stehen in **products.json** (wird vom Monitor automatisch aktualisiert, auch wenn sich ein Link ändert).

| Produkt | Artikelnr | Produkt-ID |
|---|---|---|
| PS5 Digital E-Chassis 825 GB | 5000009155 | 2530422 |
| PS5 E-Chassis + DualSense | 5000085334 | (offline – wird nachgetragen) |

## Dateien
- sites.json – überwachte Produkte (code, max_total)
- products.json – code ↔ Produkt-ID ↔ Link
- billing.json – Rechnungsadresse + Versand (Vorlage: billing.example.json)
- .env – Webhook, Bot-Token, Auto-Bestellen (Vorlage: .env.example)

## Tests
    .venv/bin/python3 monitor.py --bb-check
    BB_AUTO_SUBMIT=dry .venv/bin/python3 monitor.py --cart-test https://www.bigbang.si/tune-520bt2-crne-izdelek-5000117126/
