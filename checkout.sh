#!/bin/bash
# Checkout: ./checkout.sh <bigbang-link | artikelnummer | produkt-id>
# → laufender Bot cartet sofort und klickt 'Oddaj naročilo' (nur wenn Auto-Bestellen AN ist)
cd "$(dirname "$0")"
if [ -z "$1" ]; then echo "Nutzung: ./checkout.sh <bigbang-link | artikelnummer | produkt-id>"; exit 1; fi
echo "checkout $1" >> quick.txt
echo "🧾 Checkout an den laufenden Bot übergeben: $1"
