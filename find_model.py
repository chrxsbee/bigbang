#!/usr/bin/env python3
"""Listet OpenRouter-Modelle, die zu 'deepseek' + 'flash'/'uncensored'/'v3' passen, mit exaktem Slug."""
import os, sys, requests
from pathlib import Path
try:
    from dotenv import load_dotenv; load_dotenv(Path(__file__).with_name(".env"))
except ImportError:
    pass
key = os.getenv("OPENROUTER_API_KEY", "")
terms = [t.lower() for t in (sys.argv[1:] or ["deepseek"])]
r = requests.get("https://openrouter.ai/api/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
for m in sorted(r.json()["data"], key=lambda x: x["id"]):
    blob = (m["id"] + " " + m.get("name", "")).lower()
    if all(t in blob for t in terms):
        p = m.get("pricing", {})
        print(f'{m["id"]:55s} {m.get("name","")[:45]:45s} in ${float(p.get("prompt",0))*1e6:.2f}/M out ${float(p.get("completion",0))*1e6:.2f}/M')
