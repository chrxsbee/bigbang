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

## hifi.lu – Backend (headless, mehrere Accounts, Proxy pro Task)

Der hifi.lu-Checkout läuft **nicht mehr im Monitor-Fenster**, sondern in einem eigenen Worker-Pool im
Hintergrund. Kein Chrome-Fenster, das aufgeht und den Monitor blockiert.

    python3 monitor.py --backend --sites sites_hifi.json     # Monitor + Hintergrund-Checkouts
    python3 backend.py --api-port 8770                       # nur Backend/API, Tasks von außen
    python3 backend.py --selftest                            # Pool/Proxy/API prüfen, ohne Shop

* **Ein Worker = ein Thread + eigene Playwright-Instanz + eigener Kontext.** Tasks laufen parallel.
* **Ein Account wird nie parallel benutzt** (Sperre pro Account, eigenes Profil-Verzeichnis
  `cart-profile-<account>` → Cookies/Login bleiben erhalten).
* **Proxy pro Task**: `http://user:pw@host:8000`, `socks5://host:1080` oder leer (= direct).
  Der Kontext wird pro (Account, Proxy) neu aufgebaut, damit sich Proxies nicht vermischen.
* **Priorität**: `"priority": true` am Task schiebt ihn vor die normale Warteschlange.
* Ergebnisse: Log, Discord, `backend-tasks.jsonl`.

### Accounts (profiles.csv)
Eine Zeile pro Account, Trenner `;` – Vorlage: `profiles.example.csv`. Der Task bekommt den Account
über `profil` (Spalte `profil`). Login läuft automatisch, Adresse wird nur eingetragen, wenn das Konto
keine hinterlegt hat.

* **Gast-Checkout**: `"login": false` am Task (oder Spalte `login` = `nein`) → der Bot bestellt ohne
  Konto als Gast. Die Gast-E-Mail kommt aus `gast_email` (Spalte `gast_email`), sonst aus dem Profil,
  sonst `gast<timestamp>@example.com`. Praktisch für mehrere parallele Bestellungen ohne Account-Anlage.
  Gemessen: 3 Läufe hintereinander 10,6 / 11,7 / 12,6 s bis „Bezahlen“, ein echter Lauf bis zur
  Saferpay-Seite in 18,0 s – stabil, auch wenn die Gast-Session schon steht (dann fehlt der Button und
  der Bot geht direkt ins Adressformular).
* **Gast-Rückfall**: schlägt der Login fehl (unbekanntes Konto, falsches Passwort), läuft der Task
  automatisch als Gast weiter statt abzubrechen (`"gast_fallback": false` schaltet das ab).
* Adressformular: die Felder werden gesetzt und der „Weiter“-Button wird geprüft – bleibt er gesperrt
  (React noch nicht hydriert, Autocomplete), wird echt getippt und erneut geprüft, bis zu 3×.

### API
    curl -s -X POST localhost:8770/tasks -H 'Content-Type: application/json' -H 'X-Token: …' \
      -d '{"code":"B1166895","url":"https://www.hifi.lu/de/p/B1166895-…","api":"hifi",
           "checkout":"dry","profil":"konto1","proxy":"http://user:pw@host:8000","priority":true}'
    curl -s localhost:8770/tasks            # Status aller Tasks
    curl -s localhost:8770/health           # Zähler
    curl -s -X POST localhost:8770/tasks/<id>/cancel

### Speed
* Seitenaufbau bis `commit` statt `load`, Warten im Browser (`wait_for_function`) statt vieler Roundtrips.
* Bilder/Fonts/Media/Tracker geblockt (`BB_BLOCK_RESOURCES`).
* Adressfelder in einem Rutsch per JS, Nachfassen nur bei Fehlern.
* Warenkorb per Next.js-Server-Action: `addMultipleProductsToCart` legt die **ganze Menge in einem POST**
  in den Korb (kein Klick, kein Warten, keine N Requests), `removeProductFromCart` räumt genauso auf.
  Automatischer Rückfall auf den Klick, wenn die Action-Hash nicht lesbar ist oder die Antwort nicht
  bestätigt (`HIFI_ACTION_CART=0` schaltet den Schnellweg ab).
* Action-Hashes werden **parallel** aus den Client-Bundles geholt (ein `evaluate` mit `Promise.all`)
  und pro Worker gecacht – der Scan kostet ~0,3 s statt 2–3 s pro Task.
* Checkout-Schritte (Adresse, Versand, Zahlung, AGB) laufen als ein JS-Roundtrip pro Seite; nur
  „Weiter“ und „Bezahlen“ sind echte Klicks. Der Zahlungslink wird aus der `submitOrder`-Antwort
  gelesen, statt auf den Browser-Redirect zu warten.
* Zahlungsseite: Zahlart + AGB werden in einer Schleife gesetzt, bis „Bezahlen“ aktiv ist (die Seite
  rendert asynchron) – kein fester Timeout, kein Fehlschlag bei langsamer Antwort.
* Der Zahlungslink wird nur aus echten Redirect-Feldern (`saferpayRedirectUrl`, `worldlineRedirectUrl`, …)
  bzw. einer `paypal.com`-URL gelesen – Label-Grafiken wie `ic_paypal.svg` werden verworfen.
* Gemessener Durchlauf headless: Warenkorb ~3 s, bis „Bezahlen“ bereit ~11 s (Gast) bzw. ~20 s mit
  Login-Versuch. Vorher: 40–60 s mit sichtbarem Fenster.
* Fenster nur wenn gewollt: `python3 backend.py --show` (Debug). Standard ist headless.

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
