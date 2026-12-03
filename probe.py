#!/usr/bin/env python3
"""Diagnose je Seite: HTTP-Status, Schutz-Hinweise, JSON-LD, Textmuster mit Kontext. Schreibt zusätzlich probe.txt.
Aufruf: .venv/bin/python3 probe.py            alle Seiten
        .venv/bin/python3 probe.py smarty     nur URLs mit 'smarty'"""
import json, re, sys, time
from pathlib import Path
import monitor as m

flt = sys.argv[1].lower() if len(sys.argv) > 1 else ""
import monitor as _m
_all = json.loads(Path("sites.json").read_text(encoding="utf-8"))
_disc = _m.load_json(_m.DISCOVERED_FILE, {})
_extra = [{"name": n, "url": u, **next((l.get("product_defaults", {}) for l in _all if l.get("url") == lu), {})}
          for lu, d in _disc.items() for u, n in d.items()]
sites = [s for s in _all + _extra if s.get("type") != "listing" and flt in s["url"].lower()]
out_lines = []

def p(*a):
    line = " ".join(str(x) for x in a)
    print(line, flush=True); out_lines.append(line)

def ctx(s, pos, n=110):
    return s[max(0, pos - n): pos + n].replace("\n", " ")

for s in sites:
    p("=" * 100)
    p(s["name"], "|", s["url"], "| fetch:", s.get("fetch", "http"))
    try:
        code, html = m.fetch(s["url"], s)
    except Exception as e:
        p("  FETCH-FEHLER:", e); continue
    low = html.lower()
    prot = [k for k in ("confirm you are human", "just a moment", "cf-challenge", "captcha", "akamai", "incapsula", "datadome", "perimeterx", "access denied") if k in low]
    t = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
    p(f"  HTTP {code} | {len(html)} Zeichen | Schutz-Hinweise: {prot or '-'} | title: {t.group(1).strip()[:80] if t else '-'}")
    p("  JSON-LD/Meta:", m.jsonld_offers(html) or "keins")
    text = m.visible_text(html)
    head = text.lower()[:4000]
    if len(text) < 200:
        p("  Sichtbarer Text fast leer → Roh-HTML-Anfang:")
        p("  " + re.sub(r"\s+", " ", html[:1500]))
    for label, pats in (("OUT", m.OUT_STRONG), ("IN ", m.IN_STRONG), ("CART", m.IN_WEAK)):
        hits = sorted((mm.start(), mm.group(0)) for pat in pats for mm in [re.search(pat, head)] if mm)
        p(f"  {label}-Treffer:", hits[:4] or "-")
        for pos, _ in hits[:2]:
            p(f"      …{ctx(head, pos)}…")
    p("  Ergebnis:   ", m.heuristic(html, text, s))
    p("  Preis-Kandidaten:", re.findall(r"\d[\d  ]{2,6}(?:[.,]\d{2})?\s*(?:€|K[čc])", text)[:6])
    time.sleep(2)

Path("probe.txt").write_text("\n".join(out_lines), encoding="utf-8")
p("\n→ Ausgabe auch in probe.txt gespeichert")
for c in m._contexts.values():
    c.close()
if m._pw:
    m._pw.stop()
