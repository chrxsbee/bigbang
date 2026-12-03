# Big Bang Bot (bigbang.si)

Eigener Bot nur für Big Bang: Restock-Monitor + Auto-Cart + Checkout bis zur Bestellübersicht.
(Der PS5-Monitor im Ordner ps5-monitor macht alle anderen Shops + mimovrste-Auto-Cart.)

## Start
    cd ~/Documents/bigbang-bot
    caffeinate -i ./run.sh
Beim ersten Start öffnet sich das Cart-Fenster (Big-Bang-Tab). Dort einloggen, Fenster offen lassen,
im Terminal Enter. Danach läuft der Bot.

## Was passiert beim Restock
1. Big-Bang-Schnittstelle meldet Bestand (Abfrage alle 8 s)
2. Cart-Fenster: carten → Rechnung (billing.json) + Postversand gleichzeitig setzen  (~1 s)
3. Discord: "✅ CHECKOUT SUCCESSFUL – JETZT AUSCHECKEN" (sofort)
4. Cart-Fenster lädt die Bestellübersicht → du klickst "Oddaj naročilo" und zahlst
Klappt der Schnellweg nicht, füllt der Bot den Checkout per Klicks aus (langsamer, aber sicher).

## Dateien
- sites.json   – die überwachten Big-Bang-Produkte (code = Big-Bang-Artikelnummer)
- billing.json – Rechnungsadresse + Versand (shipping_id 9 = Post, 6 = Abholung)
- .env         – Discord-Webhook, Bot-Token für !cart

## Quicktask
Discord: `!cart <bigbang-link>`   oder Terminal: `./quick.sh <bigbang-link>`

## Tests
    .venv/bin/python3 monitor.py --bb-check          # Schnittstelle erreichbar?
    .venv/bin/python3 monitor.py --cart-test https://www.bigbang.si/tune-520bt2-crne-izdelek-5000117126/
(Testartikel wird nach Enter automatisch wieder aus dem Warenkorb entfernt.)
