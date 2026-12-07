#!/bin/bash
# priv.huncho starten
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt
python3 -m patchright install chromium >/dev/null 2>&1 || true
printf '\033]0;priv.huncho\007'
exec python3 huncho.py
