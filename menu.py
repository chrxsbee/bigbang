"""Start-Menü im Terminal (Pfeiltasten ↑/↓, Leertaste, Enter) – stellt Auto-Bestellen für diese Session ein."""
import os
import sys


def _key():
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = os.read(fd, 3).decode(errors="ignore")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    if ch == "\x03":
        raise KeyboardInterrupt
    return {"\x1b[A": "up", "\x1b[B": "down", "\r": "enter", "\n": "enter", " ": "space",
            "k": "up", "j": "down"}.get(ch, ch)


def _draw(lines, first):
    if not first:
        sys.stdout.write(f"\x1b[{len(lines)}A")
    for line in lines:
        sys.stdout.write("\x1b[2K" + line + "\n")
    sys.stdout.flush()


def select(title, options, idx=0):
    """Ein Punkt aus einer Liste. options: Liste von Texten. Rückgabe: Index."""
    print(f"\n\x1b[1m{title}\x1b[0m   (↑/↓, Enter)")
    first = True
    while True:
        _draw([("\x1b[36m❯ " + o + "\x1b[0m") if i == idx else ("  " + o) for i, o in enumerate(options)], first)
        first = False
        k = _key()
        if k == "up":
            idx = (idx - 1) % len(options)
        elif k == "down":
            idx = (idx + 1) % len(options)
        elif k.isdigit() and 1 <= int(k) <= len(options):
            idx = int(k) - 1
        elif k == "enter":
            return idx


def checklist(title, items, checked):
    """Mehrfachauswahl. items: [(key, text)], checked: set(keys). Leertaste = an/aus, a = alle, Enter = fertig."""
    print(f"\n\x1b[1m{title}\x1b[0m   (↑/↓, Leertaste = an/aus, a = alle, Enter = weiter)")
    idx, first, checked = 0, True, set(checked)
    while True:
        lines = []
        for i, (k, text) in enumerate(items):
            box = "\x1b[32m[x]\x1b[0m" if k in checked else "[ ]"
            line = f"{box} {text}"
            lines.append(("\x1b[36m❯\x1b[0m " + line) if i == idx else ("  " + line))
        _draw(lines, first)
        first = False
        k = _key()
        if k == "up":
            idx = (idx - 1) % len(items)
        elif k == "down":
            idx = (idx + 1) % len(items)
        elif k == "space":
            key = items[idx][0]
            checked.symmetric_difference_update({key})
        elif k == "a":
            checked = set() if len(checked) == len(items) else {k2 for k2, _ in items}
        elif k == "enter":
            return checked


def startup_menu(autocart, bb_sites):
    """Fragt beim Start Modus + Produkte ab und setzt sie in autocart (nur für diese Session)."""
    if not sys.stdin.isatty() or "--no-menu" in sys.argv or os.getenv("BB_MENU", "1") == "0":
        return
    modes = [("0", "AUS  – Bot geht bis zur Bestellübersicht, du klickst 'Oddaj naročilo' selbst"),
             ("dry", "DRY  – alles prüfen, Klick nur loggen (Test, bestellt nichts)"),
             ("1", "AN   – Bot klickt 'Oddaj naročilo' automatisch (verbindliche Bestellung, Vorkasse/TRR)")]
    cur = next((i for i, (k, _) in enumerate(modes) if k == autocart.BB_AUTO_SUBMIT), 0)
    try:
        i = select("Auto-Bestellen für diese Session?", [t for _, t in modes], cur)
        autocart.BB_AUTO_SUBMIT = modes[i][0]
        if autocart.BB_AUTO_SUBMIT in ("1", "dry") and bb_sites:
            prods = autocart.load_products()
            items = []
            for s in bb_sites:
                code = str(s.get("code"))
                pid = (prods.get(code) or {}).get("id")
                items.append((code, f"{s['name']}  (Artikel {code}{', ID ' + pid if pid else ''})"))
            sel = checklist("Für welche Produkte automatisch bestellen?", items,
                            autocart.BB_AUTO_SUBMIT_PRODUCTS & {c for c, _ in items} or {c for c, _ in items})
            autocart.BB_AUTO_SUBMIT_PRODUCTS = sel
    except KeyboardInterrupt:
        print("\nAbgebrochen.")
        sys.exit(0)
    name = {"0": "AUS", "dry": "DRY (Test)", "1": "AN"}[autocart.BB_AUTO_SUBMIT]
    print(f"\n→ Auto-Bestellen: \x1b[1m{name}\x1b[0m"
          + (f" für {', '.join(sorted(autocart.BB_AUTO_SUBMIT_PRODUCTS)) or 'keine Produkte'}"
             if autocart.BB_AUTO_SUBMIT != "0" else "")
          + f" | Limit {autocart.BB_MAX_TOTAL:.0f} € | Discord !checkout bestellt nur bei AN\n")
