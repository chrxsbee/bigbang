#!/bin/bash
# Quicktask: ./quick.sh <produktlink | artikelnummer | produkt-id>  → laufender Monitor cartet den Link sofort im Cart-Fenster
cd "$(dirname "$0")"
if [ -z "$1" ]; then echo "Nutzung: ./quick.sh <produktlink>"; exit 1; fi
echo "$1" >> quick.txt
echo "⚡ An den laufenden Monitor übergeben: $1"
