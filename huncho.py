#!/usr/bin/env python3
"""priv.huncho – CLI für den Big Bang Bot (Prism-Style).

Start: Doppelklick auf "priv.huncho.command"  oder  ./huncho.sh
"""
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Input, Label, RichLog, Static

import tasks as TASKS

VERSION = "1.0.0"
BASE = Path(__file__).parent
QUICK = BASE / "quick.txt"
CHECKOUTS = BASE / "checkouts.json"
RED, GREY = "#ff4d5e", "#8a8a8a"   # Rot nur noch für Fehler / Modus AN
ICE, ICE2, ICE3, FROST = "#7fdcff", "#3fb4ff", "#1f6fd1", "#e6fbff"   # Freezing-Blau

# ------------------------------------------------------------------ Pixel-Schrift
FONT = {
    "A": ["█████", "█   █", "█████", "█   █", "█   █"], "B": ["████ ", "█   █", "████ ", "█   █", "████ "],
    "C": ["█████", "█    ", "█    ", "█    ", "█████"], "E": ["█████", "█    ", "████ ", "█    ", "█████"],
    "M": ["█   █", "██ ██", "█ █ █", "█   █", "█   █"], "D": ["████ ", "█   █", "█   █", "█   █", "████ "],
    "X": ["█   █", " █ █ ", "  █  ", " █ █ ", "█   █"],
    "F": ["█████", "█    ", "████ ", "█    ", "█    "], "L": ["█    ", "█    ", "█    ", "█    ", "█████"],
    "G": ["█████", "█    ", "█  ██", "█   █", "█████"], "H": ["█   █", "█   █", "█████", "█   █", "█   █"],
    "I": ["█████", "  █  ", "  █  ", "  █  ", "█████"], "K": ["█   █", "█  █ ", "███  ", "█  █ ", "█   █"],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"], "O": ["█████", "█   █", "█   █", "█   █", "█████"],
    "P": ["█████", "█   █", "█████", "█    ", "█    "], "R": ["█████", "█   █", "████ ", "█  █ ", "█   █"],
    "S": ["█████", "█    ", "█████", "    █", "█████"], "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
    "U": ["█   █", "█   █", "█   █", "█   █", "█████"], "V": ["█   █", "█   █", "█   █", " █ █ ", "  █  "],
    ".": ["     ", "     ", "     ", "     ", "  █  "], "-": ["     ", "     ", "█████", "     ", "     "], " ": ["   ", "   ", "   ", "   ", "   "],
}


def banner(word):
    rows = [" ".join(FONT.get(c, FONT[" "])[i] for c in word.upper()) for i in range(5)]
    t = Text(justify="center")
    for i, r in enumerate(rows):
        t.append(r + "\n", style=f"bold {['#dff7ff', '#a8e9ff', ICE, ICE2, ICE3][i]}")
    return t


def lights(width=110):
    t = Text(justify="center")
    cols = [FROST, ICE, ICE2, "#9ad7f5", ICE3]
    for i in range(width // 3):
        t.append("╴•", style=cols[i % len(cols)])
        t.append(" ", style="#1a1a1a")
    return t


# ------------------------------------------------------------------ Daten / .env
def env_read():
    vals = {}
    try:
        for line in (BASE / ".env").read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
    except OSError:
        pass
    return vals


def env_write(updates):
    p = BASE / ".env"
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    done = set()
    for i, line in enumerate(lines):
        k = line.split("=", 1)[0].strip()
        if k in updates and not line.strip().startswith("#"):
            lines[i] = f"{k}={updates[k]}"
            done.add(k)
    lines += [f"{k}={v}" for k, v in updates.items() if k not in done]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def jload(name, default):
    try:
        return json.loads((BASE / name).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def send_cmd(line):
    with open(QUICK, "a", encoding="utf-8") as f:
        f.write(line.strip() + "\n")


MODE_NAMES = {"0": "AUS", "dry": "DRY", "1": "AN"}
MODE_COLORS = {"0": GREY, "dry": "#ffd24d", "1": RED}


# ------------------------------------------------------------------ Basis-Menü
class MenuScreen(Screen):
    """Prism-artiges Menü: nummerierte Punkte in Spalten, ▌ = Auswahl, Ziffern + Enter = Direktwahl."""
    TITLE_WORD = "PRIV.HUNCHO"
    COLS = 1
    HINT = "↑↓: Navigate | Enter: Select | Esc: Back | Q: Quit"

    def __init__(self):
        super().__init__()
        self.idx = 0
        self.typed = ""

    def items(self):  # [(key, label, style or None)]
        return []

    def subtitle(self):
        return Text("")

    def compose(self) -> ComposeResult:
        with Vertical(id="wrap"):
            yield Static(lights(), id="lights")
            yield Static(banner(self.TITLE_WORD), id="banner")
            yield Static(id="sub")
            yield Static("─" * 200, classes="sep")
            yield Static(id="info")
            yield Static("─" * 200, classes="sep")
            yield Static(id="menu")
            yield Static("─" * 200, classes="sep")
            yield Static(id="hint")
            yield Static("─" * 200, classes="sep")
            yield Static(id="foot")

    def on_mount(self):
        self.refresh_menu()

    def on_screen_resume(self):
        self.refresh_menu()

    def info(self):
        return Text("")

    def refresh_menu(self):
        if not self.is_mounted:
            return
        its = self.items()
        self.idx = max(0, min(self.idx, len(its) - 1))
        self.query_one("#sub", Static).update(self.subtitle())
        self.query_one("#info", Static).update(self.info())
        rows = -(-len(its) // self.COLS)
        colw = 44 if self.COLS > 1 else 160
        lines = []
        for r in range(rows):
            line = Text()
            for c in range(self.COLS):
                i = c * rows + r
                if i >= len(its):
                    break
                key, label, style = its[i]
                sel = i == self.idx
                line.append("▌" if sel else " ", style=ICE)
                line.append(f"{i + 1:02d} ", style="bold white" if sel else GREY)
                line.append("│ ", style=ICE3)
                cell = Text(label, style=("bold white" if sel else (style or "#ffffff")))
                cell.truncate(colw - 7)
                line.append(cell)
                line.append(" " * max(1, colw - 6 - len(cell.plain)))
            lines.append(line)
        self.query_one("#menu", Static).update(Text("\n").join(lines))
        self.query_one("#hint", Static).update(Text(self.HINT + f" | Input: {self.typed}_", style="white"))
        bb = self.app.bot_running()
        self.query_one("#foot", Static).update(Text.assemble(
            (f"priv.huncho v{VERSION}", GREY), ("   ·   ", "#444444"),
            ("● Bot läuft" if bb else "○ Bot gestoppt", "#4dff88" if bb else GREY)))

    def select(self, key):
        pass

    def change(self, key, d):
        pass

    def on_key(self, ev):
        # Nur hier – Unterklassen überschreiben _menu_key (Textual ruft on_key sonst pro Klasse einmal auf → doppelte Tasten)
        self._menu_key(ev)

    def _menu_key(self, ev):
        its = self.items()
        rows = -(-len(its) // self.COLS)
        k = ev.key
        if k == "up":
            self.idx = (self.idx - 1) % len(its)
        elif k == "down":
            self.idx = (self.idx + 1) % len(its)
        elif k in ("left", "right"):
            d = 1 if k == "right" else -1
            if self.COLS > 1:
                self.idx = min(len(its) - 1, max(0, self.idx + d * rows))
            else:
                self.change(its[self.idx][0], d)
        elif k.isdigit():
            self.typed += k
        elif k == "backspace":
            self.typed = self.typed[:-1]
        elif k == "enter":
            if self.typed:
                n = int(self.typed) - 1
                self.typed = ""
                if 0 <= n < len(its):
                    self.idx = n
                else:
                    self.refresh_menu()
                    return
            self.select(its[self.idx][0])
        elif k == "escape":
            self.select("back")
        elif k in ("q", "Q"):
            self.app.action_quit_all()
        else:
            return
        ev.stop()
        self.refresh_menu()


# ------------------------------------------------------------------ Dialoge
class Ask(ModalScreen):
    def __init__(self, title, placeholder="", password=False):
        super().__init__()
        self.t, self.p, self.pw = title, placeholder, password

    def compose(self):
        with Vertical(id="dlg"):
            yield Label(self.t)
            yield Input(placeholder=self.p, id="q", password=self.pw)
            yield Label(Text("Tipp: @ = Option+L  ·  Einfügen mit Cmd+V geht auch", style=GREY))

    def on_mount(self):
        self.query_one("#q", Input).focus()

    @on(Input.Submitted)
    def done(self, ev):
        self.dismiss(ev.value.strip())

    def key_escape(self):
        self.dismiss("")

    # Mac-Tastatur: Option+Taste kommt im Terminal oft als "alt+…" an statt als Zeichen → hier wieder in das Zeichen umwandeln
    MAC_ALT = {"alt+l": "@", "alt+e": "€", "alt+5": "[", "alt+6": "]", "alt+8": "{", "alt+9": "}", "alt+7": "|",
               "alt+n": "~", "alt+shift+7": "\\", "alt+@": "@", "alt+at": "@"}

    def on_key(self, ev):
        ch = self.MAC_ALT.get(ev.key)
        if ch:
            inp = self.query_one("#q", Input)
            inp.insert_text_at_cursor(ch)
            ev.stop()
            ev.prevent_default()


class Confirm(ModalScreen):
    def __init__(self, text):
        super().__init__()
        self.t = text

    def compose(self):
        with Vertical(id="dlg"):
            yield Label(self.t)
            yield Label(Text("\nY = Ja    N / Esc = Nein", style="bold"))

    def on_key(self, ev):
        if ev.key in ("y", "Y", "j", "J"):
            self.dismiss(True)
        elif ev.key in ("n", "N", "escape"):
            self.dismiss(False)
        ev.stop()


# ------------------------------------------------------------------ Screens
class MainMenu(MenuScreen):
    COLS = 3
    HINT = "↑↓←→: Navigate | Enter: Select | F1: Checkouts | Q: Quit"

    def subtitle(self):
        e = env_read()
        return Text.assemble((f"Version: {VERSION}", ICE), (" | ", ICE3), ("User: Chris", ICE), (" | ", ICE3),
                             ("Discord: " + ("✓" if e.get("DISCORD_WEBHOOK") else "–"), ICE), justify="center")

    def info(self):
        a = self.app
        tf = a.task_file.name if a.task_file else "–"
        return Text(f"Tasks: {tf} ({a.task_summary()})   ·   Quick-Modus: {MODE_NAMES.get(a.mode)}",
                    style="white", justify="center")

    def items(self):
        a = self.app
        def lab(k, c):
            if k in CHECKOUT_SHOPS:   # Bot-Shop: nur der Name
                return c["title"] + ("  (läuft)" if a.mon_running(k) else "")
            return f"{c['title']}  (Monitor{' läuft' if a.mon_running(k) else ''})"
        mons = [(f"mon:{k}", lab(k, c), "#4dff88" if a.mon_running(k) else None) for k, c in SHOP_MONITORS.items()]
        ai = ("allin", "ALL-IN  (läuft)" if a.mon_running("all") else "ALL-IN  (alle Shops)",
              "#4dff88" if a.mon_running("all") else ICE)
        return [("bigbang", "BIGBANG", None), ai, *mons,
                ("mimovrste", "MIMOVRSTE (bald)", "#555555"),
                ("settings", "SETTINGS", None), ("checkouts", "CHECKOUTS", None), ("exit", "EXIT", None)]

    def select(self, key):
        if key == "bigbang":
            self.app.push_screen(BigBangMenu())
        elif key == "allin":
            self.app.push_screen(AllInMenu())
        elif key.startswith("mon:"):
            self.app.push_screen(MonitorMenu(key[4:]))
        elif key == "settings":
            self.app.push_screen(SettingsMenu())
        elif key == "checkouts":
            self.app.push_screen(CheckoutsScreen())
        elif key in ("exit", "back"):
            self.app.action_quit_all()

    def key_f1(self):
        self.app.push_screen(CheckoutsScreen())


class BigBangMenu(MenuScreen):
    TITLE_WORD = "BIGBANG"
    HINT = "↑↓: Navigate | ←→: Ändern | Enter: Select | Esc: Back"

    def subtitle(self):
        return Text("bigbang.si  ·  Tasks aus CSV  ·  Monitor + Auto-Cart + Checkout", style=ICE, justify="center")

    def info(self):
        a = self.app
        e = env_read()
        acc = TASKS.account(a.sites) if a.sites else None
        login = f"Login: {acc['email']} (Task-Datei)" if acc else ("Login: .env" if (e.get("BB_EMAIL") and e.get("BB_PASSWORD")) else "Login: manuell im Fenster")
        tf = a.task_file.name if a.task_file else "keine Datei gewählt"
        return Text.assemble(("Tasks: ", "white"), (tf, f"bold {ICE}"), (f"  ({a.task_summary()})", "white"),
                             ("   ·   ", GREY), (login, "white"), ("   ·   Status: ", "white"),
                             ({None: ("…", GREY), True: ("✓", "#4dff88"), False: ("fehlt", RED)}[a.logged_in]), justify="center")

    def items(self):
        a = self.app
        qm = "  ".join(f"[{MODE_NAMES[m]}]" if m == a.mode else f" {MODE_NAMES[m]} " for m in ("0", "dry", "1"))
        tf = a.task_file.name if a.task_file else "–"
        run = "TASKS ANZEIGEN (läuft)" if a.bot_running() else "START TASKS"
        return [("files", f"TASKS WÄHLEN   [{tf}]", None),
                ("start", run, "#4dff88"),
                ("checkout", "QUICK CHECKOUT  (Link / Artikelnr / ID)", None),
                ("cart", "QUICK CART  (bis Bestellübersicht)", None),
                ("mode", f"QUICK-MODUS:  ◂ {qm} ▸   (für Quick Checkout + Discord !checkout)", MODE_COLORS[a.mode]),
                ("new", "NEUE TASK-DATEI", None),
                ("back", "BACK", None)]

    def change(self, key, d):
        if key == "mode":
            o = ["0", "dry", "1"]
            self.app.set_mode(o[(o.index(self.app.mode) + d) % 3])
        self.refresh_menu()

    def select(self, key):
        a = self.app
        if key == "files":
            a.push_screen(TaskFileMenu())
        elif key == "start":
            if a.bot_running():
                a.push_screen(TaskScreen())
            elif not a.task_file:
                a.push_screen(TaskFileMenu())
            else:
                a.push_screen(TaskPreview(a.task_file))
        elif key == "mode":
            self.change("mode", 1)
        elif key == "checkout":
            a.quick("checkout")
        elif key == "cart":
            a.quick("cart")
        elif key == "new":
            def mk(name):
                if not name:
                    return
                fn = re.sub(r"[^a-zA-Z0-9_\-]+", "_", name.strip()).strip("_") or "tasks"
                path = TASKS.TASK_DIR / f"{fn}.csv"
                if path.exists():
                    a.notify(f"{path.name} gibt es schon", severity="warning")
                    return
                TASKS.write_template(path, [])
                a.task_file = path
                a.notify(f"{path.name} angelegt – jetzt Tasks hinzufügen", timeout=4)
                a.push_screen(TaskPreview(path))
            a.push_screen(Ask("Name der neuen Task-Datei", "z.B. drop_freitag"), mk)
        elif key == "back":
            a.pop_screen()


class TaskFileMenu(MenuScreen):
    TITLE_WORD = "TASKS"
    HINT = "↑↓: Navigate | Enter: Datei wählen | Esc: Back"

    def subtitle(self):
        return Text("Task-Datei wählen  ·  Ordner: tasks/", style=ICE, justify="center")

    def items(self):
        its = []
        for f in TASKS.list_files():
            try:
                sites, errs = TASKS.load(f)
                desc = f"{len(sites)} Tasks" + (f", {len(errs)} Fehler" if errs else "")
            except Exception as e:  # noqa: BLE001
                desc = f"Fehler: {str(e)[:40]}"
            its.append((str(f), f"{f.name:<28} {desc}", ICE if self.app.task_file == f else None))
        return (its or [("none", "keine Task-Dateien in tasks/", GREY)]) + [("back", "BACK", None)]

    def select(self, key):
        if key == "back":
            self.app.pop_screen()
        elif key != "none":
            self.app.task_file = Path(key)
            self.app.pop_screen()
            self.app.push_screen(TaskPreview(Path(key)))


def _rows(path):
    """Alle Zeilen der Task-Datei (auch inaktive) als Dicts."""
    return [r for r in TASKS._read(path) if any(r.values())]


def _write_rows(path, rows):
    TASKS.write_template(path, [[r.get(h, "") for h in TASKS.HEADER] for r in rows])


def _orders_txt(v):
    try:
        n = int(float(v or 1))
    except ValueError:
        return str(v)
    return "unbegrenzt" if n == 0 or n >= 99 else str(n)


class TaskPreview(MenuScreen):
    TITLE_WORD = "TASKS"
    HINT = "↑↓: Navigate | Enter: Task bearbeiten / Select | D: Task löschen | Esc: Back"

    def __init__(self, path):
        super().__init__()
        self.path = Path(path)

    def subtitle(self):
        run = "  ·  Bot läuft – gespeicherte Änderungen gelten sofort" if self.app.bot_running() else ""
        return Text(f"{self.path.name}{run}", style=ICE, justify="center")

    def info(self):
        try:
            _, errs = TASKS.load(self.path)
        except Exception as e:  # noqa: BLE001
            errs = [str(e)]
        if errs:
            return Text("⚠️ " + " | ".join(errs)[:200], style=RED, justify="center")
        return Text("Task                            Modus       Menge  Bestellungen  Limit    Zahlung   Versand   Profil   (PRE = Precart)",
                    style=GREY, justify="left")

    def items(self):
        try:
            rows = _rows(self.path)
        except Exception:  # noqa: BLE001
            rows = []
        its = []
        for i, r in enumerate(rows, 1):
            mode = TASKS.MODES.get((r.get("modus") or "aus").lower(), "0")
            aktiv = (r.get("aktiv") or "").lower() in TASKS.YES
            pre = (r.get("precart") or "").lower() in ("ja", "yes", "1", "x", "an", "true")
            txt = (f"{(r.get('task') or '?')[:30]:<30}  {MODE_NAMES[mode]:<5}{' PRE' if pre else '    '}  ×{r.get('menge') or 1:<4}  "
                   f"{_orders_txt(r.get('bestellungen')):<12}  ≤{r.get('limit') or '?':<6}€  {r.get('zahlung') or 'predracun':<9} "
                   f"{r.get('versand') or 'post':<9} {r.get('profil') or 'konto'}" + ("  🔑" if r.get("email") else "")
                   + ("" if aktiv else "   (inaktiv)"))
            its.append((f"task:{i}", txt, (MODE_COLORS[mode] if mode != "0" else "#ffffff") if aktiv else GREY))
        return its + [("start", "▶  START" if not self.app.bot_running() else "▶  ZUR TASK-ANSICHT", "#4dff88"),
                      ("add", "+ TASK HINZUFÜGEN  (Link / Artikelnr / ID)", None), ("back", "BACK", None)]

    def select(self, key):
        a = self.app
        if key.startswith("task:"):
            a.push_screen(TaskEditor(self.path, int(key[5:]) - 1))
        elif key == "start":
            a.task_file = self.path
            if a.bot_running():
                a.push_screen(TaskScreen())
            else:
                a.open_tasks()
        elif key == "add":
            a.push_screen(Ask("Task hinzufügen – Big-Bang-Link, Artikelnummer oder Produkt-ID (Modus erst DRY)",
                              "z.B. https://www.bigbang.si/…-izdelek-5000117126/  oder  2530422"), self._added)
        elif key == "back":
            a.pop_screen()

    def _added(self, v):
        if v:
            ok, msg = self.app.add_task(self.path, v)
            self.app.notify(msg, severity="information" if ok else "error", timeout=6)
            self.refresh_menu()

    def _menu_key(self, ev):
        its = self.items()
        cur = its[self.idx][0] if its else ""
        if ev.key in ("d", "D", "delete") and cur.startswith("task:"):
            n = int(cur[5:])

            def rm(ok):
                if ok:
                    rows = _rows(self.path)
                    if 1 <= n <= len(rows):
                        rows.pop(n - 1)
                        _write_rows(self.path, rows)
                        self.app._load_task_names()
                    self.refresh_menu()
            self.app.push_screen(Confirm(f"Task {n} aus {self.path.name} löschen?"), rm)
            ev.stop()
            return
        super()._menu_key(ev)


class TaskEditor(MenuScreen):
    """Eine Task-Zeile bearbeiten: ←→ ändert Werte, Enter tippt Text, SPEICHERN schreibt die CSV (gilt sofort im Bot)."""
    TITLE_WORD = "TASKS"
    HINT = "↑↓: Feld | ←→: Wert ändern | Enter: eingeben | S: Speichern | Esc: Zurück"
    ENUMS = {"modus": ["aus", "dry", "an"], "zahlung": ["predracun", "karte"], "versand": ["post", "abholung"],
             "aktiv": ["ja", "nein"], "precart": ["nein", "ja"]}

    def __init__(self, path, idx):
        super().__init__()
        self.path, self.row_idx = Path(path), idx
        rows = _rows(self.path)
        self.row = dict(rows[idx]) if 0 <= idx < len(rows) else {h: "" for h in TASKS.HEADER}
        self.dirty = False

    def subtitle(self):
        return Text(f"{self.path.name}  ·  Task {self.row_idx + 1}" + ("  ·  ● ungespeichert" if self.dirty else "  ·  gespeichert"),
                    style=(RED if self.dirty else ICE), justify="center")

    def info(self):
        return Text("Änderungen mit SPEICHERN (oder Taste S) übernehmen – läuft der Bot, gelten sie sofort", style=GREY, justify="center")

    def items(self):
        r = self.row
        mode = TASKS.MODES.get((r.get("modus") or "aus").lower(), "0")
        pw = "●●●●●●" if r.get("passwort") else "–"
        return [("task", f"Name:          {r.get('task') or '–'}", None),
                ("produkt", f"Produkt:       {r.get('produkt') or '–'}", None),
                ("menge", f"Menge:         ◂ {r.get('menge') or 1} ▸   Stück pro Bestellung (max. im Warenkorb)", None),
                ("bestellungen", f"Bestellungen:  ◂ {_orders_txt(r.get('bestellungen'))} ▸   wie oft dieser Task bestellen darf", None),
                ("modus", f"Modus:         ◂ {MODE_NAMES[mode]} ▸   AUS = bis Übersicht · DRY = prüfen · AN = bestellen", MODE_COLORS[mode]),
                ("precart", f"Ablauf:        ◂ {'PRECART' if (r.get('precart') or '').lower() in ('ja', 'yes', '1', 'x', 'an', 'true') else 'Monitor'} ▸   "
                            "Monitor = bei Restock carten · Precart = liegt schon im Warenkorb, Warenkorb überwachen", None),
                ("limit", f"Limit:         ◂ {r.get('limit') or 750} € ▸   max. Gesamtsumme pro Bestellung (←→ ±50, Enter = genau)", None),
                ("zahlung", f"Zahlung:       ◂ {r.get('zahlung') or 'predracun'} ▸", None),
                ("versand", f"Versand:       ◂ {r.get('versand') or 'post'} ▸", None),
                ("profil", f"Profil:        ◂ {r.get('profil') or 'konto'} ▸   Rechnungsadresse aus profiles.csv", None),
                ("email", f"Login E-Mail:  {r.get('email') or '– (manuell im Fenster einloggen)'}", None),
                ("passwort", f"Passwort:      {pw}", None),
                ("intervall", f"Intervall:     ◂ {r.get('intervall') or 8} s ▸   Abstand der Bestandsprüfung", None),
                ("aktiv", f"Aktiv:         ◂ {r.get('aktiv') or 'ja'} ▸", None),
                ("save", "SPEICHERN", "#4dff88"),
                ("back", "ZURÜCK", None)]

    def _set(self, k, v):
        self.row[k] = str(v)
        self.dirty = True

    def change(self, key, d):
        r = self.row
        def num(k, default):
            try:
                return int(float(r.get(k) or default))
            except ValueError:
                return default
        if key == "menge":
            self._set("menge", min(10, max(1, num("menge", 1) + d)))
        elif key == "bestellungen":
            steps = list(range(1, 21)) + [0]   # 0 = unbegrenzt
            cur = num("bestellungen", 1)
            cur = 0 if cur >= 99 else cur
            i = steps.index(cur) if cur in steps else 0
            self._set("bestellungen", steps[(i + d) % len(steps)])
        elif key == "limit":
            self._set("limit", max(50, num("limit", 750) + 50 * d))
        elif key == "intervall":
            self._set("intervall", min(60, max(4, num("intervall", 8) + d)))
        elif key == "profil":
            profs = list(TASKS.load_profiles().keys())
            cur = (r.get("profil") or "konto").lower()
            i = profs.index(cur) if cur in profs else 0
            self._set("profil", profs[(i + d) % len(profs)])
        elif key in self.ENUMS:
            vals = self.ENUMS[key]
            cur = (r.get(key) or vals[0]).lower()
            cur = {"0": "aus", "1": "an", "test": "dry"}.get(cur, cur)
            i = vals.index(cur) if cur in vals else 0
            self._set(key, vals[(i + d) % len(vals)])
        self.refresh_menu()

    def select(self, key):
        if key in ("menge", "bestellungen", "intervall", "profil") or key in self.ENUMS:
            self.change(key, 1)
        elif key in ("task", "produkt", "email", "limit"):
            labels = {"task": "Name des Tasks", "produkt": "Big-Bang-Link, Artikelnummer oder Produkt-ID",
                      "email": "Big-Bang-E-Mail (leer = manuell einloggen)", "limit": "Limit in € (Gesamtsumme pro Bestellung)"}

            def got(v, k=key):
                if v is not None and (v or k == "email"):
                    self._set(k, v.replace(";", ","))
                    self.refresh_menu()
            self.app.push_screen(Ask(labels[key], self.row.get(key, "")), got)
        elif key == "passwort":
            def gotpw(v):
                if v:
                    self._set("passwort", v)
                    self.refresh_menu()
            self.app.push_screen(Ask("Big-Bang-Passwort (bleibt lokal in der Task-Datei)", "", password=True), gotpw)
        elif key == "save":
            self.save()
        elif key == "back":
            if self.dirty:
                self.app.push_screen(Confirm("Änderungen nicht gespeichert – verwerfen?"),
                                     lambda ok: self.app.pop_screen() if ok else None)
            else:
                self.app.pop_screen()

    def save(self):
        rows = _rows(self.path)
        if 0 <= self.row_idx < len(rows):
            rows[self.row_idx] = self.row
        else:
            rows.append(self.row)
        _write_rows(self.path, rows)
        self.dirty = False
        self.app._load_task_names()
        try:
            _, errs = TASKS.load(self.path)
        except Exception as e:  # noqa: BLE001
            errs = [str(e)]
        self.app.notify("Gespeichert" + (" – Bot übernimmt es sofort" if self.app.bot_running() else "")
                        + (f"  ⚠️ {errs[0]}" if errs else ""), severity="error" if errs else "information", timeout=5)
        self.refresh_menu()

    def _menu_key(self, ev):
        if ev.key in ("s", "S"):
            self.save()
            ev.stop()
            return
        if ev.key == "escape":
            self.select("back")
            ev.stop()
            return
        super()._menu_key(ev)


class SettingsMenu(MenuScreen):
    TITLE_WORD = "SETTINGS"
    HINT = "↑↓: Navigate | ←→: Ändern | Enter: Select | Esc: Back"

    def __init__(self):
        super().__init__()
        e = env_read()
        self.e = e
        self.def_mode = e.get("BB_AUTO_SUBMIT", "0") if e.get("BB_AUTO_SUBMIT", "0") in MODE_NAMES else "0"
        self.clearcart = e.get("BB_CLEAR_CART", "1") != "0"
        self.warmup = e.get("BB_WARMUP", "1") != "0"

    def subtitle(self):
        return Text("Nur Bot-Verhalten · Konto, Adressen, Zahlung, Versand, Mengen & Limits stehen in den CSV-Dateien",
                    style=ICE, justify="center")

    def items(self):
        e = self.e
        return [("tasks", "TASK-DATEIEN ÖFFNEN  (Ordner tasks/ – Produkt, Menge, Modus, Limit, Zahlung, Versand, Profil, Login)", None),
                ("profiles", "PROFILE ÖFFNEN  (profiles.csv – Rechnungs- und Lieferadressen)", None),
                ("clearcart", f"WARENKORB BEIM START LEEREN:  ◂ {'AN' if self.clearcart else 'AUS'} ▸", None),
                ("warmup", f"WARM-UP-RUN VOR DEM DROP:  ◂ {'AN' if self.warmup else 'AUS'} ▸   (Probe-Checkout mit JBL, wird wieder entfernt)", None),
                ("def_mode", f"QUICK-MODUS beim Start:  ◂ {MODE_NAMES[self.def_mode]} ▸   (C / !checkout)", None),
                ("webhook", "DISCORD WEBHOOK:  " + ("✓ gesetzt" if e.get("DISCORD_WEBHOOK") else "– fehlt (Enter = setzen)"), None),
                ("bot", "DISCORD BOT (!checkout):  " + ("✓ gesetzt" if e.get("DISCORD_BOT_TOKEN") else "– fehlt"), None),
                ("hooktest", "WEBHOOK TESTEN (3 Beispiel-Nachrichten)", None),
                ("save", "SPEICHERN", "#4dff88"),
                ("back", "BACK", None)]

    def change(self, key, d):
        if key == "def_mode":
            o = ["0", "dry", "1"]
            self.def_mode = o[(o.index(self.def_mode) + d) % 3]
        elif key == "clearcart":
            self.clearcart = not self.clearcart
        elif key == "warmup":
            self.warmup = not self.warmup
        self.refresh_menu()

    def select(self, key):
        if key in ("def_mode", "clearcart", "warmup"):
            self.change(key, 1)
        elif key == "tasks":
            TASKS.TASK_DIR.mkdir(exist_ok=True)
            subprocess.Popen(["open", str(TASKS.TASK_DIR)])
        elif key == "profiles":
            TASKS.ensure_profiles()
            subprocess.Popen(["open", str(TASKS.PROFILES)])
        elif key == "webhook":
            def setw(v):
                if v:
                    env_write({"DISCORD_WEBHOOK": v})
                    self.e = env_read()
                    self.refresh_menu()
            self.app.push_screen(Ask("Discord-Webhook-URL", "https://discord.com/api/webhooks/…"), setw)
        elif key == "hooktest":
            r = subprocess.run([sys.executable, str(BASE / "monitor.py"), "--hook-test"], cwd=str(BASE),
                               capture_output=True, text=True, timeout=60)
            self.app.notify((r.stdout.strip().splitlines() or ["fertig"])[-1][:120], timeout=4)
        elif key == "save":
            env_write({"BB_AUTO_SUBMIT": self.def_mode, "BB_CLEAR_CART": "1" if self.clearcart else "0",
                       "BB_WARMUP": "1" if self.warmup else "0"})
            self.app.mode = self.def_mode
            self.app.notify("Gespeichert (gilt ab nächstem Bot-Start)", timeout=3)
        elif key == "back":
            self.app.pop_screen()


class CheckoutsScreen(MenuScreen):
    TITLE_WORD = "CHECKOUTS"
    HINT = "Esc: Back"

    def subtitle(self):
        return Text("Verlauf (checkouts.json)", style=ICE, justify="center")

    def items(self):
        rows = jload("checkouts.json", [])[-14:][::-1]
        col = {"ordered": "#4dff88", "ready": "#4da6ff", "dry": "#ffd24d", "blocked": RED, "failed": RED}
        its = [(f"r{i}", f"{r.get('time', '')}  {r.get('status', '').upper():8} {r.get('product', '')[:40]}  {r.get('detail', '')[:50]}",
                col.get(r.get("status"), None)) for i, r in enumerate(rows)]
        return (its or [("none", "noch keine Checkouts", GREY)]) + [("back", "BACK", None)]

    def select(self, key):
        if key == "back":
            self.app.pop_screen()


# ------------------------------------------------------------------ Task-Ansicht
DELAYS = [10, 15, 20, 25, 30, 45, 60, 90, 120, 180, 300]

# Shop-Monitore (je ein eigener Prozess: monitor.py --sites <datei>) – laufen parallel zum Big-Bang-Bot
SHOP_MONITORS = {
    "hifi": {"title": "HIFI.LU", "label": "hifi.lu", "file": "sites_hifi.json", "cur": "€", "delay": 30,
             "link_re": r"hifi\.lu/(?:[a-z]{2}/)?p/([A-Za-z0-9]+)[-\w]*", "example": "https://www.hifi.lu/de/p/…",
             "info": "hifi.lu  ·  Restock-Monitor + Auto-Checkout (pro Produkt AUS / DRY / AN)  ·  Profil aus profiles.csv"},
    "mex": {"title": "MEDIAEXPERT", "label": "mediaexpert.pl", "file": "sites_mediaexpert.json", "cur": "zł", "delay": 30,
            "link_re": r"mediaexpert\.pl/((?:[a-z0-9-]+/)+[a-z0-9-]+)", "example": "https://www.mediaexpert.pl/gaming/…",
            "info": "mediaexpert.pl  ·  Restock-Monitor  ·  Discord-Ping bei Bestand (kein Auto-Cart)"},
    "eci": {"title": "ECI", "label": "elcorteingles.es", "file": "sites_eci.json", "cur": "€", "delay": 30,
            "link_re": r"elcorteingles\.es/([a-z0-9-]+/A\d+[-\w]*)/?", "example": "https://www.elcorteingles.es/videojuegos/A…",
            "info": "El Corte Inglés (elcorteingles.es)  ·  Restock-Monitor  ·  Discord-Ping bei Bestand (kein Auto-Cart)"},
}
for _k, _c in SHOP_MONITORS.items():
    _c["tag"] = Path(_c["file"]).stem
ALLIN = {"title": "ALL-IN", "label": "all-in", "tag": "allin", "cur": "€", "delay": 30,
         "info": "Alle Shop-Monitore in EINEM Durchlauf (ein Chrome-Fenster)  ·  Discord-Ping bei Bestand"}


CHECKOUT_SHOPS = {"hifi"}   # Shops mit Auto-Checkout


def _profile_row():
    try:
        import shopcheckout
        return shopcheckout.load_profile()
    except Exception:  # noqa: BLE001
        return {}
CO_NAMES = {"0": "nur Monitor", "dry": "DRY bis Bezahlen", "1": "AN: kauft"}
PAY_NAMES = {"": "Zahlart aus Profil", "visa": "Visa", "mastercard": "Mastercard", "amex": "Amex", "paypal": "PayPal"}


def mon_cfg(key):
    return ALLIN if key == "all" else SHOP_MONITORS[key]


def mon_file(key):
    return BASE / SHOP_MONITORS[key]["file"]


def mon_delay_file(key):
    return BASE / f".delay-{mon_cfg(key)['tag']}"


def mon_delay(key):
    try:
        return max(5, int(float(mon_delay_file(key).read_text().strip())))
    except Exception:  # noqa: BLE001
        return mon_cfg(key)["delay"]


def mon_sites(key):
    if key == "all":
        return [x for k in SHOP_MONITORS for x in mon_sites(k)]
    try:
        return json.loads(mon_file(key).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def mon_save(key, xs):
    mon_file(key).write_text(json.dumps(xs, ensure_ascii=False, indent=2), encoding="utf-8")


def mon_new_site(key, url, code):
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    if key == "hifi":
        slug = slug.split("-", 1)[-1]
        return {"name": f"{slug.replace('-', ' ')[:40]} – hifi.lu", "url": url, "code": code, "shop": "hifi.lu (LU)",
                "api": "hifi", "fetch": "browser", "wait_ms": 1500, "llm": False, "priority": True, "enabled": True}
    if key == "eci":
        name = re.sub(r"^A\d+-", "", slug).replace("-", " ")[:50]
        return {"name": f"{name} – El Corte Inglés", "url": url, "code": code, "shop": "elcorteingles.es (ES)",
                "api": "eci", "fetch": "browser", "llm": False, "priority": True, "enabled": True}
    return {"name": f"{slug.replace('-', ' ')[:50]} – Media Expert", "url": url, "shop": "mediaexpert.pl (PL)",
            "api": "mediaexpert", "fetch": "browser", "currency": "zł", "llm": False, "priority": True, "enabled": True}


class MonitorMenu(MenuScreen):
    HINT = "↑↓: Navigate | ←→: Delay ändern | Enter: Select | Esc: Back"

    def __init__(self, key):
        super().__init__()
        self.key = key
        self.cfg = mon_cfg(key)
        self.TITLE_WORD = self.cfg["title"]

    def subtitle(self):
        if self.key in CHECKOUT_SHOPS:
            self.HINT = "↑↓ | Enter: an/aus | ←→: Checkout AUS/DRY/AN bzw. Delay | Z: Zahlart | L: Limit | N: Menge | B: Bestellungen | Esc"
        return Text(self.cfg["info"], style=ICE, justify="center")

    def info(self):
        xs = mon_sites(self.key)
        on = sum(1 for x in xs if x.get("enabled", True))
        run = self.app.mon_running(self.key)
        t = Text.assemble(("Produkte: ", "white"), (f"{on} von {len(xs)} aktiv", f"bold {ICE}"),
                          (f"   ·   Datei: {self.cfg['file']}   ·   Status: ", "white"),
                          ("läuft" if run else "gestoppt", "#4dff88" if run else GREY), justify="center")
        if self.key in CHECKOUT_SHOPS:
            armed = [x for x in xs if x.get("enabled", True) and str(x.get("checkout", "0")) in ("dry", "1")]
            prof = _profile_row()
            login = prof.get("email") if (prof.get("email") and prof.get("passwort")) else "fehlt (profiles.csv)"
            bot = ", ".join(f"{x['name'].split(' – ')[0]} [{CO_NAMES[str(x['checkout'])].split(':')[0]} · {PAY_NAMES.get(x.get('zahlung', ''), 'Profil')}]" for x in armed) or "keine – auf einem Produkt ←→ drücken"
            t.append("\n")
            t.append(Text.assemble(("CHECKOUT-BOT: ", f"bold {RED if any(str(x['checkout']) == '1' for x in armed) else ICE}"), (bot, "white"),
                                   ("   ·   Login: ", "white"), (login, ICE if "@" in login else RED),
                                   ("   ·   Zahlart Profil: ", "white"), (PAY_NAMES.get(prof.get("zahlung", "").lower(), "Visa"), ICE)))
        return t

    def items(self):
        k = self.key
        run = self.app.mon_running(k)
        xs = mon_sites(k)
        rows = [("start", "MONITOR ANZEIGEN (läuft)" if run else "START MONITOR", "#4dff88"),
                ("delay", f"DELAY:  ◂ {mon_delay(k)}s ▸   (Pause zwischen den Runden · wirkt sofort, auch im laufenden Monitor)", ICE),
                ("add", f"PRODUKT HINZUFÜGEN  ({self.cfg['label']}-Link)", None)]
        if xs:
            rows.append(("allon", "ALLE AN", None) if not all(x.get("enabled", True) for x in xs) else ("alloff", "ALLE AUS", None))
        for i, x in enumerate(xs):
            co = ""
            if k in CHECKOUT_SHOPS:
                m = str(x.get("checkout", "0"))
                pay = PAY_NAMES.get(x.get("zahlung", ""), "Profil")
                co = f"   [{CO_NAMES[m]}" + (f" · {x.get('qty', 1)}× · ≤{float(x.get('max_total') or 0):.0f}€ · max {x.get('max_orders', 1)} Best. · {pay}" if m != "0" else "") + "]"
            rows.append((f"t{i}", ("● " if x.get("enabled", True) else "○ ") + x.get("name", "?") + co,
                         (MODE_COLORS.get(str(x.get("checkout", "0"))) if k in CHECKOUT_SHOPS and str(x.get("checkout", "0")) != "0" else None)
                         if x.get("enabled", True) else "#555555"))
        if run:
            rows.append(("stop", "STOP MONITOR", RED))
        rows.append(("back", "BACK", None))
        return rows

    def _menu_key(self, ev):
        its = self.items()
        key = its[self.idx][0] if its else ""
        if self.key in CHECKOUT_SHOPS and key.startswith("t") and ev.key in ("z", "Z"):   # Zahlart je Produkt
            i = int(key[1:])
            xs = mon_sites(self.key)
            o = ["", "visa", "mastercard", "amex", "paypal"]
            cur = xs[i].get("zahlung", "")
            xs[i]["zahlung"] = o[(o.index(cur if cur in o else "") + 1) % len(o)]
            if not xs[i]["zahlung"]:
                xs.__getitem__(i).pop("zahlung", None)
            mon_save(self.key, xs)
            self._changed()
            ev.stop()
            return
        if self.key in CHECKOUT_SHOPS and key.startswith("t") and ev.key in ("l", "L", "n", "N", "b", "B"):
            i = int(key[1:])
            xs = mon_sites(self.key)
            what = {"l": ("max_total", "Limit in € pro Bestellung (Gesamtpreis)", float(xs[i].get("max_total") or 0) or ""),
                    "n": ("qty", "Menge pro Bestellung (Stück)", xs[i].get("qty", 1)),
                    "b": ("max_orders", "Wie oft bestellen? (Zahl, 0 = unbegrenzt)", xs[i].get("max_orders", 1))}[ev.key.lower()]

            def setv(v, i=i, what=what):
                try:
                    n = float((v or "").replace(",", ".").replace("€", "").strip())
                except ValueError:
                    if v:
                        self.app.notify("Bitte eine Zahl eingeben", severity="error")
                    return
                ys = mon_sites(self.key)
                ys[i][what[0]] = (99 if what[0] == "max_orders" and n <= 0 else int(n)) if what[0] != "max_total" else n
                mon_save(self.key, ys)
                self._changed()
            self.app.push_screen(Ask(f"{what[1]} – {xs[i].get('name', '')}", str(what[2])), setv)
            ev.stop()
            return
        super()._menu_key(ev)

    def change(self, key, d):
        if key.startswith("t") and self.key in CHECKOUT_SHOPS:   # ←→ auf Produkt: Checkout AUS → DRY → AN
            i = int(key[1:])
            xs = mon_sites(self.key)
            o = ["0", "dry", "1"]
            cur = str(xs[i].get("checkout", "0"))
            xs[i]["checkout"] = o[(o.index(cur if cur in o else "0") + d) % 3]
            if xs[i]["checkout"] != "0":
                xs[i].setdefault("qty", 1)
                xs[i].setdefault("max_orders", 1)
                if not xs[i].get("max_total"):
                    xs[i]["max_total"] = 1000
            mon_save(self.key, xs)
            self._changed()
            return
        if key == "delay":
            cur = mon_delay(self.key)
            nxt = [x for x in DELAYS if x > cur] if d > 0 else [x for x in DELAYS if x < cur][::-1]
            mon_delay_file(self.key).write_text(str(nxt[0] if nxt else cur))
            self.refresh_menu()

    def _changed(self):
        if self.app.mon_running(self.key):
            self.app.notify("Gespeichert – wirkt nach Neustart des Monitors (STOP → START)", timeout=5)
        self.refresh_menu()

    def select(self, key):
        a, k = self.app, self.key
        if key == "delay":
            def setd(v):
                try:
                    n = max(5, min(3600, int(float((v or "").strip().rstrip("s")))))
                except ValueError:
                    if v:
                        a.notify("Bitte eine Zahl in Sekunden eingeben", severity="error")
                    return
                mon_delay_file(k).write_text(str(n))
                self.refresh_menu()
            a.push_screen(Ask("Delay zwischen den Runden in Sekunden (min. 5)", str(mon_delay(k))), setd)
        elif key == "start":
            armed = [x for x in mon_sites(k) if x.get("enabled", True) and str(x.get("checkout", "0")) == "1"] if k in CHECKOUT_SHOPS or k == "all" else []
            if armed and not a.mon_running(k):
                a.push_screen(Confirm("⚠️  Produkte im Modus AN bestellen bei Restock VERBINDLICH (bis zur Saferpay-Zahlung):\n  "
                                      + "\n  ".join(f"{x['name']}  ×{x.get('qty', 1)}, Limit {float(x.get('max_total') or 0):.0f} €" for x in armed)
                                      + "\n\nStarten?"), lambda ok: a.start_mon(k) if ok else None)
            else:
                a.start_mon(k)
        elif key == "stop":
            a.stop_mon(k)
            self.refresh_menu()
        elif key in ("allon", "alloff"):
            xs = mon_sites(k)
            for x in xs:
                x["enabled"] = key == "allon"
            mon_save(k, xs)
            self._changed()
        elif key.startswith("t"):
            xs = mon_sites(k)
            i = int(key[1:])
            xs[i]["enabled"] = not xs[i].get("enabled", True)
            mon_save(k, xs)
            self._changed()
        elif key == "add":
            def add(link):
                m = re.search(self.cfg["link_re"], link or "")
                if not m:
                    if link:
                        a.notify(f"Kein {self.cfg['label']}-Produktlink", severity="error")
                    return
                if k == "hifi":
                    code, url = m.group(1), "https://www.hifi.lu/de/p/" + m.group(0).split("/p/", 1)[1]
                elif k == "eci":
                    url = "https://www.elcorteingles.es/" + m.group(1) + "/"
                    code = re.search(r"/(A\d+)", url).group(1)
                else:
                    url = "https://www.mediaexpert.pl/" + m.group(1)
                    code = url
                xs = mon_sites(k)
                if any(str(x.get("code") or x.get("url")) == code or x.get("url") == url for x in xs):
                    a.notify("Wird schon überwacht", severity="warning")
                    return
                xs.append(mon_new_site(k, url, code))
                mon_save(k, xs)
                a.notify("Hinzugefügt" + (" – wirkt nach Neustart des Monitors" if a.mon_running(k) else ""), timeout=5)
                self.refresh_menu()
            a.push_screen(Ask(f"{self.cfg['label']}-Produktlink einfügen", self.cfg["example"]), add)
        elif key == "back":
            a.pop_screen()


class AllInMenu(MonitorMenu):
    def __init__(self):
        super().__init__("all")

    def info(self):
        parts = []
        for k, c in SHOP_MONITORS.items():
            xs = mon_sites(k)
            parts.append(f"{c['label']}: {sum(1 for x in xs if x.get('enabled', True))}/{len(xs)}")
        run = self.app.mon_running("all")
        return Text.assemble(("Aktive Produkte – ", "white"), ("   ·   ".join(parts), f"bold {ICE}"), ("   ·   Status: ", "white"),
                             ("läuft" if run else "gestoppt", "#4dff88" if run else GREY), justify="center")

    def items(self):
        run = self.app.mon_running("all")
        rows = [("start", "ALL-IN ANZEIGEN (läuft)" if run else "START ALL-IN MONITOR", "#4dff88"),
                ("delay", f"DELAY:  ◂ {mon_delay('all')}s ▸   (Pause zwischen den Runden · wirkt sofort)", ICE)]
        for k, c in SHOP_MONITORS.items():
            xs = mon_sites(k)
            rows.append((f"shop:{k}", f"{c['title']:<12} {sum(1 for x in xs if x.get('enabled', True))} von {len(xs)} Produkten aktiv   (Enter = Produkte an/aus)", None))
        if run:
            rows.append(("stop", "STOP ALL-IN", RED))
        rows.append(("back", "BACK", None))
        return rows

    def select(self, key):
        if key.startswith("shop:"):
            self.app.push_screen(MonitorMenu(key[5:]))
        else:
            super().select(key)


class MonitorScreen(Screen):
    def __init__(self, key):
        super().__init__()
        self.key = key

    def compose(self):
        with Vertical(id="wrap"):
            yield Static(id="title")
            yield Static("─" * 220, classes="sep")
            yield RichLog(id="hlog", wrap=False, markup=False, max_lines=4000)
            yield Static("─" * 220, classes="sep")
            yield Static(Text("Esc: Menü (Monitor läuft weiter) | X: Stop", style="white"), id="hint")

    def on_mount(self):
        self.update_title()
        log = self.query_one("#hlog", RichLog)
        for t in self.app.mon(self.key)["lines"]:
            log.write(t)
        self.filled = True

    def update_title(self):
        a, k = self.app, self.key
        m = a.mon(k)
        run = a.mon_running(k)
        self.query_one("#title", Static).update(Text.assemble(
            ("priv.huncho", f"bold {ICE}"), (" - CLI [", GREY), (VERSION, "white"), ("] | Site: ", GREY), (mon_cfg(k)["label"], ICE2),
            (f" | Produkte: {len([x for x in mon_sites(k) if x.get('enabled', True)])} | Delay: {mon_delay(k)}s", GREY),
            (f" | Restocks: {m['stats']['in']}", "#4dff88"), (f" | Fehler: {m['stats']['err']}", RED),
            (" | Status: ", GREY), ("läuft" if run else "gestoppt", "#4dff88" if run else GREY)))

    def on_key(self, ev):
        a = self.app
        if ev.key == "escape":
            a.pop_screen()
        elif ev.key in ("x", "X"):
            a.push_screen(Confirm(f"{mon_cfg(self.key)['label']}-Monitor stoppen?"),
                          lambda ok: (a.stop_mon(self.key), a.pop_screen()) if ok else None)
        else:
            return
        ev.stop()


class TaskScreen(Screen):
    def compose(self):
        with Vertical(id="wrap"):
            yield Static(id="title")
            yield Static("─" * 220, classes="sep")
            yield RichLog(id="tasks", wrap=False, markup=False, max_lines=4000)
            yield RichLog(id="raw", wrap=True, markup=False, max_lines=4000)
            yield Static("─" * 220, classes="sep")
            yield Static(Text("L: Login | S: Skip | E: Tasks bearbeiten | C: Quick Checkout | K: Quick Cart | M: Quick-Modus | Tab: Log | Esc: Menü | X: Stop",
                              style="white"), id="hint")

    def on_mount(self):
        self.query_one("#raw").display = False
        self.update_title()
        self.call_after_refresh(self._fill)

    def _fill(self):
        self.filled = True
        t, r = self.query_one("#tasks", RichLog), self.query_one("#raw", RichLog)
        for line in self.app.task_lines:
            t.write(line)
        for line in self.app.raw_lines[-800:]:
            r.write(line)

    def update_title(self):
        a = self.app
        self.query_one("#title", Static).update(Text.assemble(
            ("priv.huncho", f"bold {ICE}"), (" - CLI [", GREY), (VERSION, "white"), ("] | Site: ", GREY), ("BigBang SI", ICE2),
            (f" | Running Task(s): {len(a.sites) if a.bot_running() else 0} | ", GREY),
            (f"Carted: {a.stats['carted']}", "#4da6ff"), (" | ", GREY), (f"Checkouts: {a.stats['checkouts']}", "#4dff88"),
            (" | ", GREY), (f"Failed: {a.stats['failed']}", RED), (" | Quick: ", GREY),
            (MODE_NAMES[a.mode], f"bold {MODE_COLORS[a.mode]}"), (" | Tasks: ", GREY),
            (a.task_file.name if a.task_file else "–", ICE), (" | Login: ", GREY),
            ({None: ("…", GREY), True: ("✓", "#4dff88"), False: ("fehlt", RED)}[a.logged_in])))

    def on_key(self, ev):
        a, k = self.app, ev.key
        if k in ("l", "L"):
            a.login_done()
        elif k in ("s", "S"):
            a.stdin("skip")
        elif k in ("c", "C"):
            a.quick("checkout")
        elif k in ("k", "K"):
            a.quick("cart")
        elif k in ("m", "M"):
            o = ["0", "dry", "1"]
            a.set_mode(o[(o.index(a.mode) + 1) % 3])
        elif k in ("e", "E"):
            if a.task_file:
                a.push_screen(TaskPreview(a.task_file))
        elif k == "tab":
            t, r = self.query_one("#tasks"), self.query_one("#raw")
            t.display, r.display = r.display, t.display
        elif k == "escape":
            a.pop_screen()
        elif k in ("x", "X"):
            a.push_screen(Confirm("Bot stoppen? (schließt auch das Cart-Fenster)"),
                          lambda ok: (a.stop_bot(), a.pop_screen()) if ok else None)
        else:
            return
        ev.stop()


# ------------------------------------------------------------------ App
class Huncho(App):
    TITLE = "priv.huncho"
    CSS = f"""
    Screen {{ background: #000000; color: #ffffff; }}
    #wrap {{ padding: 0 2; }}
    #lights {{ height: 1; }}
    #banner {{ height: 6; content-align: center middle; }}
    #sub {{ height: 1; }}
    #info {{ height: auto; }}
    .sep {{ height: 1; color: #3a3a3a; }}
    #menu {{ height: auto; min-height: 5; padding: 1 0; }}
    #hint {{ height: 1; }}
    #foot {{ height: 1; }}
    #title {{ height: 1; }}
    #tasks, #raw {{ height: 1fr; background: #000000; scrollbar-color: {ICE3}; }}
    #dlg {{ width: 80; height: auto; border: heavy {ICE}; padding: 1 2; background: #0a0a0a; }}
    Ask, Confirm {{ align: center middle; }}
    Input {{ background: #111111; border: tall {ICE3}; }}
    """

    def __init__(self):
        super().__init__()
        e = env_read()
        self.mode = e.get("BB_AUTO_SUBMIT", "0") if e.get("BB_AUTO_SUBMIT", "0") in MODE_NAMES else "0"
        self.sel = {c.strip() for c in e.get("BB_AUTO_SUBMIT_PRODUCTS", "5000009155,5000085334").split(",") if c.strip()}
        self.limit = int(float(e.get("BB_MAX_TOTAL", "750") or 750))
        last = jload(".huncho.json", {}).get("task_file")
        files = TASKS.list_files()
        self.task_file = next((f for f in files if f.name == last), None) or next((f for f in files if f.name == "drop_ps5.csv"), None)
        self.sites, self.names = [], {}
        self.proc = None
        self.logged_in = None
        self.task_lines, self.raw_lines = [], []
        self.stats = {"carted": 0, "checkouts": 0, "failed": 0}
        self.active = "System"
        self.last_state = {}
        self.quick_n = 0
        self._load_task_names()

    def on_mount(self):
        self.push_screen(MainMenu())

    # ---------- Bot-Prozess
    def bot_running(self):
        return bool(self.proc and self.proc.poll() is None)

    def _load_task_names(self):
        try:
            self.sites, _ = TASKS.load(self.task_file) if self.task_file else ([], [])
        except Exception:  # noqa: BLE001
            self.sites = []
        self.names = {s["name"]: i + 1 for i, s in enumerate(self.sites)}

    def task_summary(self):
        if not self.task_file:
            return "–"
        try:
            sites, errs = TASKS.load(self.task_file)
        except Exception:  # noqa: BLE001
            return "Fehler beim Lesen"
        cnt = {m: sum(1 for x in sites if x["mode"] == m) for m in ("1", "dry", "0")}
        parts = [f"{n}× {MODE_NAMES[m]}" for m, n in cnt.items() if n]
        return f"{len(sites)} Tasks" + (": " + ", ".join(parts) if parts else "") + (f", {len(errs)} Fehler" if errs else "")

    def open_tasks(self):
        if self.bot_running():
            self.push_screen(TaskScreen())
            return
        if not self.task_file:
            self.notify("Erst TASKS WÄHLEN", severity="warning")
            return
        try:
            sites, errs = TASKS.load(self.task_file)
        except Exception as e:  # noqa: BLE001
            self.notify(f"Task-Datei kaputt: {e}", severity="error", timeout=10)
            return
        if not sites:
            self.notify("Keine aktiven Tasks in der Datei" + (f" ({errs[0]})" if errs else " – Spalte 'aktiv' auf ja?"),
                        severity="error", timeout=8)
            return
        self._load_task_names()
        armed = [f"{x['name']}  ×{x.get('qty', 1)} Stück, {'UNBEGRENZT' if x.get('max_orders', 1) >= 99 else x.get('max_orders', 1)}"
                 f" Bestellung(en), Limit {x['max_total']:.0f} € pro Bestellung" + ("  [PRECART]" if x.get("precart") else "")
                 for x in sites if x["mode"] == "1"]
        if armed:
            self.push_screen(Confirm("⚠️  Tasks im Modus AN bestellen bei Restock VERBINDLICH:\n  " + "\n  ".join(armed)
                                     + "\n\nStarten?"), lambda ok: self._start() if ok else None)
        else:
            self._start()

    def _profile_dir(self):
        """Browser-Profil dieser Instanz (pro Account eins – siehe autocart._profile_dir)."""
        import autocart as _ac
        acc = TASKS.account(self.sites) if self.sites else None
        return _ac._profile_dir((acc or {}).get("email") or os.environ.get("BB_EMAIL", ""))

    def _cleanup_old(self):
        """Reste vom letzten Lauf MIT DEMSELBEN Profil beenden – andere Instanzen (andere Accounts) laufen weiter."""
        killed = 0
        prof = self._profile_dir()
        for pat in (f"user-data-dir={re.escape(str(prof))}( |$)", f"monitor.py --notify-start --no-menu --tasks {re.escape(str(self.task_file))}$"):
            try:
                r = subprocess.run(["pkill", "-f", pat], capture_output=True)
                killed += 1 if r.returncode == 0 else 0
            except Exception:  # noqa: BLE001
                pass
        if killed:
            time.sleep(1.5)
        for f in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            try:
                (prof / f).unlink()
            except Exception:  # noqa: BLE001
                pass
        return killed

    def _start(self):
        (BASE / ".huncho.json").write_text(json.dumps({"task_file": self.task_file.name}), encoding="utf-8")
        if self._cleanup_old():
            self.task("System", "Alte Bot-/Chrome-Reste vom letzten Lauf beendet", "#6e6e6e")
        env = dict(os.environ, BB_AUTO_SUBMIT=self.mode, BB_MAX_TOTAL=str(self.limit), BB_MENU="0", PYTHONUNBUFFERED="1")
        self.proc = subprocess.Popen([sys.executable, "-u", str(BASE / "monitor.py"), "--notify-start", "--no-menu",
                                      "--tasks", str(self.task_file)],
                                     cwd=str(BASE), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=True)
        self.logged_in = None
        self.last_state = {}
        self.warming = False
        self.task("System", f"Starting {len(self.sites)} task(s) aus {self.task_file.name} … Cart-Fenster öffnet sich", ICE)
        self.push_screen(TaskScreen())
        self._reader()

    @work(thread=True)
    def _reader(self):
        for line in self.proc.stdout:
            self.call_from_thread(self.on_bot_line, line.rstrip("\n"))
        code = self.proc.wait()
        self.call_from_thread(self.task, "System", f"Bot beendet (Code {code})", RED)

    def stdin(self, text):
        if self.bot_running():
            self.proc.stdin.write(text + "\n")
            self.proc.stdin.flush()

    def login_done(self):
        self.stdin("")
        self.task("System", "Login bestätigt – prüfe…", "#4da6ff")

    # ---------- Shop-Monitore (hifi.lu, mediaexpert.pl …) – je eigener Prozess, parallel zum Big-Bang-Bot
    def mon(self, key):
        if not hasattr(self, "mons"):
            self.mons = {}
        return self.mons.setdefault(key, {"proc": None, "lines": [], "stats": {"in": 0, "err": 0}, "state": {}})

    def mon_running(self, key):
        p = self.mon(key)["proc"]
        return bool(p and p.poll() is None)

    def any_mon_running(self):
        return any(self.mon_running(k) for k in [*SHOP_MONITORS, "all"])

    def start_mon(self, key):
        m, cfg = self.mon(key), mon_cfg(key)
        if self.mon_running(key):
            self.push_screen(MonitorScreen(key))
            return
        if not any(x.get("enabled", True) for x in mon_sites(key)):
            self.notify("Keine aktiven Produkte", severity="error")
            return
        if key == "all":   # Einzel-Monitore stoppen, sonst würde doppelt geprüft
            running = [k for k in SHOP_MONITORS if self.mon_running(k)]
            for k in running:
                self.stop_mon(k)
            if running:
                self.notify("Einzel-Monitore gestoppt (" + ", ".join(SHOP_MONITORS[k]["label"] for k in running) + ") – All-in übernimmt", timeout=6)
            files = ",".join(c["file"] for c in SHOP_MONITORS.values())
        else:
            if self.mon_running("all"):
                self.notify("All-in-Monitor läuft schon und prüft diesen Shop mit", severity="warning", timeout=6)
                return
            files = cfg["file"]
        prof = BASE / f"browser-profile-{cfg['tag']}"
        try:
            subprocess.run(["pkill", "-f", f"user-data-dir={re.escape(str(prof))}( |$)"], capture_output=True)
            subprocess.run(["pkill", "-f", f"monitor.py --sites {re.escape(files)}( |$)"], capture_output=True)
        except Exception:  # noqa: BLE001
            pass
        for f in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            try:
                (prof / f).unlink()
            except Exception:  # noqa: BLE001
                pass
        if not mon_delay_file(key).exists():
            mon_delay_file(key).write_text(str(mon_delay(key)))
        env = dict(os.environ, PYTHONUNBUFFERED="1", BB_MENU="0", CHECK_INTERVAL=str(mon_delay(key)))
        m["proc"] = subprocess.Popen([sys.executable, "-u", str(BASE / "monitor.py"), "--sites", files, "--tag", cfg["tag"], "--no-menu"],
                                     cwd=str(BASE), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=True)
        self.mon_line(key, "System", f"{cfg['label']}-Monitor startet … (Chrome-Fenster öffnet sich, bitte offen lassen)", ICE)
        self.push_screen(MonitorScreen(key))
        self._mon_reader(key, m["proc"])

    def stop_mon(self, key):
        p = self.mon(key)["proc"]
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGINT)
                p.wait(timeout=8)
            except Exception:  # noqa: BLE001
                p.kill()

    def stop_all_mons(self):
        for k in [*SHOP_MONITORS, "all"]:
            self.stop_mon(k)

    @work(thread=True)
    def _mon_reader(self, key, proc):
        for line in proc.stdout:
            self.call_from_thread(self.on_mon_line, key, line.rstrip("\n"))
        code = proc.wait()
        self.call_from_thread(self.mon_line, key, "System", f"{mon_cfg(key)['label']}-Monitor beendet (Code {code})", RED)

    def mon_line(self, key, who, msg, color="white"):
        m = self.mon(key)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        xs = mon_sites(key)
        names = [x.get("name") for x in xs]
        tag = f"Task [{names.index(who) + 1:>3}]" if who in names else "System    "
        label = mon_cfg(key)["label"]
        if key == "all" and who in names:   # All-in: Shop je Zeile anzeigen
            label = (xs[names.index(who)].get("shop") or label).split(" ")[0]
        t = Text.assemble((f"[{ts}] ", "#6e6e6e"), (f"[{label}] ", ICE2), (tag + " ", "#c8c8c8"), (msg, color))
        m["lines"].append(t)
        m["lines"] = m["lines"][-3000:]
        scr = self.screen
        if isinstance(scr, MonitorScreen) and scr.key == key and getattr(scr, "filled", False):
            try:
                scr.query_one("#hlog", RichLog).write(t)
                scr.update_title()
            except Exception:  # noqa: BLE001
                pass

    def on_mon_line(self, key, line):
        m, cur = self.mon(key), mon_cfg(key)["cur"]
        p = re.sub(r"^\[[\d\- :]+\]\s*", "", line).strip()
        if not p:
            return
        mm = re.match(r"(.+?): (IN STOCK|out) \| ([^|]*) \| (.*)$", p)
        if mm:
            name, price, why = mm.group(1), mm.group(3).strip(), mm.group(4)
            cur = next((x.get("currency", "€") for x in mon_sites(key) if x.get("name") == name), cur)
            pr = f"{price} {cur}" if price not in ("", "None") else "–"
            info = re.sub(r"^[a-z]+-(?:atp|html): ", "", why)
            if mm.group(2) == "IN STOCK":
                if m["state"].get(name) != "in":
                    m["stats"]["in"] += 1
                    self.mon_line(key, name, f"IN STOCK! ({pr}) – Discord-Ping raus  [{info}]", "bold #4dff88")
                else:
                    self.mon_line(key, name, f"Still in stock ({pr})", "#2f8f5a")
                m["state"][name] = "in"
            else:
                m["state"][name] = "out"
                shop = " – nur im Laden" if "nur im Laden" in why else ""
                self.mon_line(key, name, f"Check Stock: Out of Stock ({pr}){shop} – Waiting for Restock…", "#d4a017")
            return
        mt = re.match(r"▶ Task-Start: (.+?) \[", p)
        if mt:
            m["active"] = mt.group(1)
            self.mon_line(key, m["active"], "Checkout startet …", "bold #ff4dff")
            return
        if re.match(r"(\[hifi \+|🔥|🔑|⛔|🛒|↩️|✅ hifi|🧪|❌ hifi|⚠️ hifi|✅ Cart|💸|💳|❌ Checkout)", p) or "[hifi +" in p:
            who = m.get("active", "System") if "[hifi +" in p else "System"
            col = ("bold #4dff88" if re.search(r"✅ hifi.lu Bestellung|Warm-up ✅|💸|💳", p) else RED if re.search(r"❌|⛔", p)
                   else "#4da6ff" if "🧪" in p else "#7fa7c2")
            if "🔥" in p and "[hifi +" not in p:
                who = "System"
            self.mon_line(key, who, re.sub(r"^\[hifi (\+\s*[\d.]+s)\]\s*", r"[\1] ", p)[:220], col)
            if re.search(r"✅ hifi.lu Bestellung", p):
                m["stats"]["in"] += 0
            return
        if re.search(r"HTTP \d+|Fetch-Fehler|Fehler bei|nicht gefunden|Bot-Schutz|Traceback|Error", p):
            m["stats"]["err"] += 1
            self.mon_line(key, "System", p[:200], RED)
        elif re.search(r"Browser: |Start: |Challenge|Monitor-Delay|Browser-Runde", p):
            self.mon_line(key, "System", p[:200], "#7fa7c2" if "Browser-Runde" not in p else "#5a5a5a")

    def stop_bot(self):
        if self.bot_running():
            try:
                os.killpg(self.proc.pid, signal.SIGINT)
                self.proc.wait(timeout=8)
            except Exception:  # noqa: BLE001
                self.proc.kill()

    def action_quit_all(self):
        if self.bot_running() or self.any_mon_running():
            self.push_screen(Confirm("Bot/Monitor läuft noch – stoppen und beenden?"),
                             lambda ok: (self.stop_bot(), self.stop_all_mons(), self.exit()) if ok else None)
        else:
            self.exit()

    # ---------- Tasks verwalten (CSV)
    def _bb_lookup(self, text):
        """Link / Artikelnr / ID → (code, id, name, url, info) über die Big-Bang-Schnittstelle."""
        t = text.strip().split()[0]
        m = re.search(r"izdelek-(\d+)", t)
        if m:
            body = {"code": [m.group(1)]}
        elif re.fullmatch(r"\d{10}", t):
            body = {"code": [t]}
        elif re.fullmatch(r"\d{5,9}", t):
            body = {"id": [t]}
        else:
            return None, "Nicht erkannt – Big-Bang-Link, 10-stellige Artikelnummer oder Produkt-ID eingeben"
        item = None
        try:
            try:
                from curl_cffi import requests as rq
                kw = {"impersonate": "chrome"}
            except ImportError:
                import requests as rq
                kw = {}
            r = rq.post("https://www.bigbang.si/api/nuxtapi/catalog/products/", timeout=20,
                        headers={"Content-Type": "application/json", "Origin": "https://www.bigbang.si",
                                 "Referer": "https://www.bigbang.si/"},
                        json={**body, "only_available": False, "limit": 5,
                              "response_fields": ["id", "code", "title", "is_available", "price_custom", "url_without_domain"]}, **kw)
            items = (r.json().get("data") or {}).get("items") or []
            item = items[0] if items else None
        except Exception:  # noqa: BLE001
            pass
        if item:
            code = str(item["code"])
            url = "https://www.bigbang.si" + item["url_without_domain"] if item.get("url_without_domain") else f"https://www.bigbang.si/izdelek-{code}/"
            info = f"{'auf Lager' if item.get('is_available') else 'nicht verfügbar'}, {item.get('price_custom')} €"
            return (code, str(item.get("id") or ""), item.get("title") or f"Artikel {code}", url, info), ""
        if "code" in body:
            code = body["code"][0]
            return (code, "", (t.rstrip("/").split("/")[-1][:40] if m else f"Artikel {code}"),
                    t if m else f"https://www.bigbang.si/izdelek-{code}/", "offline – wird überwacht"), ""
        return None, f"Produkt-ID {t} bei Big Bang nicht gefunden"

    def add_task(self, path, text):
        res, err = self._bb_lookup(text)
        if not res:
            return False, err
        code, pid, name, url, info = res
        rows = [r for r in TASKS._read(path) if any(r.values())] if Path(path).exists() else []
        prof = next(iter(k for k in TASKS.load_profiles() if k != "konto"), "konto")
        out = [[r.get(h, "") for h in TASKS.HEADER] for r in rows]
        new = {"task": name[:40], "produkt": url, "menge": "1", "bestellungen": "1", "modus": "dry", "limit": str(self.limit),
               "zahlung": "predracun", "versand": "post", "profil": prof, "intervall": "8", "aktiv": "ja"}
        out.append([new.get(h, "") for h in TASKS.HEADER])
        TASKS.write_template(path, out)
        self._load_task_names()
        return True, f"Task hinzugefügt: {name} ({info}) – Modus DRY, in der Datei auf 'an' stellen für echte Bestellung"

    def delete_task(self, path, n):
        sites, _ = TASKS.load(path)
        name = sites[n - 1]["name"] if 1 <= n <= len(sites) else None
        rows = [r for r in TASKS._read(path) if any(r.values())]
        idx = next((i for i, r in enumerate(rows) if (r.get("task") or "") == name), None)
        if idx is not None:
            rows.pop(idx)
        TASKS.write_template(path, [[r.get(h, "") for h in TASKS.HEADER] for r in rows])
        self._load_task_names()
        self.notify("Task gelöscht", timeout=3)

    # ---------- Runtime-Befehle
    def push_runtime(self):
        if self.bot_running():
            send_cmd(f"mode {self.mode}")
            send_cmd("products " + ",".join(sorted(self.sel)))

    def set_mode(self, m):
        def apply(ok=True):
            if ok:
                self.mode = m
                self.push_runtime()
                self._refresh()
        if m == "1" and self.bot_running():
            self.push_screen(Confirm(f"Auto-Bestellen AN schalten? Quick Checkout bestellt dann verbindlich (Limit laut Task-Datei)."), apply)
        else:
            apply()

    def quick(self, kind):
        if not self.bot_running():
            self.notify("Quick Checkout braucht das offene Cart-Fenster: erst START TASKS, dann in der Task-Ansicht C drücken",
                        severity="warning", timeout=6)
            return
        label = "🧾 Checkout" if kind == "checkout" else "🛒 Cart"
        warn = "  (Modus AN → bestellt wirklich!)" if (kind == "checkout" and self.mode == "1") else f"  (Modus {MODE_NAMES[self.mode]})"

        def go(v):
            if v:
                send_cmd(("checkout " if kind == "checkout" else "") + v)
                self.quick_n += 1
                self.task(f"Q{self.quick_n}", f"{label} gesendet: {v}", "#ff4dff")
        self.push_screen(Ask(label + " – Link, Artikelnummer oder Produkt-ID" + (warn if kind == "checkout" else ""),
                             "z.B. 2530422  oder  https://www.bigbang.si/…-izdelek-5000009155/"), go)

    def _refresh(self):
        scr = self.screen
        if isinstance(scr, MenuScreen):
            scr.refresh_menu()
        elif isinstance(scr, TaskScreen) and scr.is_mounted:
            try:
                scr.update_title()
            except Exception:  # noqa: BLE001
                pass

    # ---------- Log → Tasks
    def task(self, who, msg, color="white"):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        n = self.names.get(who)
        tag = f"Task [{n:>3}]" if n else ("Task [  Q]" if who.startswith(("Q", "CHECKOUT")) else "System    ")
        t = Text.assemble((f"[{ts}] ", "#6e6e6e"), ("[BigBang SI] ", ICE2), (tag + " ", "#c8c8c8"), (msg, color))
        self.task_lines.append(t)
        self.task_lines = self.task_lines[-3000:]
        if isinstance(self.screen, TaskScreen) and getattr(self.screen, "filled", False):
            try:
                self.screen.query_one("#tasks", RichLog).write(t)
                self.screen.update_title()
            except Exception:  # noqa: BLE001  (Screen baut sich gerade auf)
                pass

    def checkout_log(self, status, detail):
        rows = jload("checkouts.json", [])
        rows.append({"time": datetime.now().strftime("%d.%m. %H:%M:%S"), "status": status,
                     "product": self.active, "detail": detail})
        CHECKOUTS.write_text(json.dumps(rows[-200:], ensure_ascii=False, indent=1), encoding="utf-8")

    def on_bot_line(self, line):
        self.raw_lines.append(line)
        self.raw_lines = self.raw_lines[-4000:]
        if isinstance(self.screen, TaskScreen) and getattr(self.screen, "filled", False):
            try:
                self.screen.query_one("#raw", RichLog).write(line)
            except Exception:  # noqa: BLE001
                pass
        p = re.sub(r"^\[[\d\- :]+\]\s*", "", line).strip()
        if not p:
            return
        m = re.match(r"(.+?): (IN STOCK|out) \| ([^|]*) \| (.*)$", p)
        if m and m.group(1) in self.names:
            name, price, why = m.group(1), m.group(3).strip(), m.group(4)
            if m.group(2) == "IN STOCK":
                if self.last_state.get(name) == "in":
                    self.task(name, f"Still in stock ({price} €) – Task wurde schon ausgelöst", "#2f8f5a")
                else:
                    self.task(name, f"In Stock! ({price} €) – Adding to cart…", "bold #4dff88")
                self.last_state[name] = "in"
            elif (self.last_state.__setitem__(name, "out") or True) and ("offline" in why or "nicht gelistet" in why or "404" in why):
                self.task(name, "Product offline – Waiting for Restock…", "#b38600")
            else:
                self.task(name, f"Check Stock: Out of Stock ({price} €) – Waiting for Restock…", "#d4a017")
            return
        mt = re.search(r"▶ Task-Start: (.+)$", p)
        if mt:
            name = mt.group(1).strip()
            self.active = name if name in self.names else (name if name.startswith(("QUICK", "CHECKOUT")) else self.active)
            if name.startswith(("QUICK", "CHECKOUT")):
                self.quick_n += 0
            return
        if "🔥 Warm-up-Run startet" in p:
            self.active = "System"
            self.warming = True
        elif re.search(r"🔥 Warm-up-Run (✅|⚠️|Fehler)", p):
            self.warming = False
        if re.search(r"Quicktask angenommen|!checkout angenommen", p):
            mc = re.search(r"→ (\d+)", p)
            hit = next((s["name"] for s in self.sites if mc and str(s["code"]) == mc.group(1)), None)
            self.active = hit or f"Q{max(1, self.quick_n)}"
        who = self.active
        rules = [
            (r"Quicktask angenommen|!checkout angenommen", None, "#ff4dff"),
            (r"Versuch \d+: \{'added': True", "Added to cart!", "#4dd2ff"),
            (r"Versuch \d+: \{'added': False.*?'why': '([^']*)'", "Add to cart: {0} – retrying…", "#ff8c4d"),
            (r"Ping raus", "Pulling Checkout-Data… (Rechnung + Post gesetzt)", "#4da6ff"),
            (r"\[BB-Zahlung.*payment=2.*✅", "Payment set: Po predračunu ✓", "#4da6ff"),
            (r"\[BB-Zahlung.*nicht bestätigt|\[BB-Zahlung\] ❌", "Payment NICHT bestätigt – prüfen!", RED),
            (r"Übersicht ✅ geprüft|Bestellübersicht erreicht", "Checkout ready – Bestellübersicht offen", "bold #4dd2ff"),
            (r"\[BB-Bestellung\] Prüfung: (.*)", "Safety-Check: {0}", "#c8c8c8"),
            (r"\[BB-Bestellung\] Prüfung \(Schnittstelle\): (.*)", "Safety-Check: {0}", "#c8c8c8"),
            (r"Aktion: Bestellung über Schnittstelle abschicken", "Submitting Order (direkt)…", "bold #ffffff"),
            (r"🧾 (Bestätigungsseite.*|Danke-Seite.*)", "{0}", "#6e6e6e"),
            (r"⚠️ (Big Bang zeigt nach der Bestellung.*)", "{0}", RED),
            (r"🔄 (Task-Datei neu geladen.*)", "{0}", ICE),
            (r"🔁 (.*)", "{0}", "#ff4dff"),
            (r"DRY-RUN", "DRY: würde jetzt 'Oddaj naročilo' klicken – klickt NICHT", "bold #ffd24d"),
            (r"🧹 DRY: (.*)", "{0}", "#7fa7c2"),
            (r"↩️ (.*)", "{0}", "#ff8c4d"),
            (r"Aktion: Klick auf button 'Oddaj naročilo'", "Submitting Order…", "bold #ffffff"),
            (r"Bestellung abgeschickt|Big Bang bestätigt die Bestellung", "Successfully checked out! 🎉", "bold #4dff88"),
            (r"keine Bestätigung erkannt", "Submit: Ergebnis unklar – NICHT nochmal bestellen", f"bold {RED}"),
            (r"⛔ (.*)", "Stopped: {0}", RED),
            (r"Big Bang lehnt ab: (.*)|Auto-Cart fehlgeschlagen: (.*)", "Failed: {0}", RED),
            (r"Checkout-Vorausfüllen hängt|hängt bei", "Checkout hängt – Klickweg/Fenster prüfen", RED),
            (r"⚙️ (.*)", "{0}", "#ff4dff"),
            (r"Cart-Fenster eingeloggt", "Login OK – Monitoring started", "#4dff88"),
            (r"⛔ (.*)", "{0}", RED),
            (r"✅ (Cart-Fenster eingeloggt – geht weiter)", "{0}", "#4dff88"),
            (r"🔑 Login-Prüfung negativ: (.*)", "Login-Prüfung: {0}", RED),
            (r"🔑 Auto-Login ✅.*", "Auto-Login OK", "#4dff88"),
            (r"🔑 (Auto-Login (?:fehlgeschlagen|Fehler|❌).*)", "{0}", RED),
            (r"🔑 Auto-Login bei Big Bang", "Logging in…", ICE),
            (r"🔑 Login aus Task-Datei: (.*)", "Account: {0}", ICE),
            (r"🗂️ (Tab für Task .*)", "{0}", "#6e6e6e"),
            (r"🧹 (Warenkorb beim Start geleert.*)", "{0}", ICE),
            (r"📌 (Precart .*KAUFBAR.*)", "{0}", "bold #4dff88"),
            (r"📌 (.*)", "{0}", ICE),
            (r"\[BB-Precart \+\s*([\d.]+)s\].*'customer_ok': True.*'shipping_ok': True", "Precart: Rechnung + Post gesetzt ({0}s)", "#4dd2ff"),
            (r"⚡ (Light-Mode.*)", "{0}", "#6e6e6e"),
            (r"🔥 (Warm-up-Run startet.*)", "{0}", ICE),
            (r"🔥 (Warm-up: .*)", "{0}", "#ffd24d"),
            (r"🔥 (Warm-up-Run ✅.*)", "{0}", "#4dff88"),
            (r"🔥 (Warm-up-Run (?:⚠️|Fehler).*)", "{0}", RED),
            (r"🧹 (Warenkorb ist leer)", "{0}", "#6e6e6e"),
            (r"🧹 (Warenkorb leeren fehlgeschlagen.*)", "{0}", RED),
            (r"⚠️ Task-Datei: (.*)", "Task-Datei: {0}", RED),
            (r"📄 (Task-Datei .*)", "{0}", "#6e6e6e"),
            (r"bigbang: (nicht eingeloggt|Cloudflare.*|Seite lädt nicht)", "Waiting for Login: {0} → im Cart-Fenster einloggen, dann L", "bold #ffd24d"),
            (r"Discord aktiv", "Discord !cart / !checkout aktiv", "#6e6e6e"),
            (r"Start: \d+ Seiten", "Tasks running", "#6e6e6e"),
        ]
        for pat, msg, color in rules:
            mm = re.search(pat, p)
            if not mm:
                continue
            groups = [g for g in mm.groups() if g] if mm.groups() else []
            if getattr(self, "warming", False) and "🔥" not in p and "⛔" not in p and "geht weiter" not in p:
                if msg:
                    self.task("System", "Warm-up · " + msg.format(*(groups or [""])), "#7fa7c2")
                return
            if "Cart-Fenster eingeloggt" in p:
                self.logged_in = True
            if "nicht eingeloggt" in p:
                self.logged_in = False
            if "added': True" in p:
                self.stats["carted"] += 1
            if "Bestellung abgeschickt" in p or "Big Bang bestätigt die Bestellung" in p:
                self.stats["checkouts"] += 1
                self.checkout_log("ordered", p[-80:])
            elif "DRY-RUN" in p:
                self.checkout_log("dry", "würde bestellen")
            elif "Übersicht ✅ geprüft" in p or "Bestellübersicht erreicht" in p:
                self.checkout_log("ready", "Bestellübersicht offen")
            elif color == RED:
                self.stats["failed"] += 1
                if "⛔" in p or "lehnt ab" in p or "fehlgeschlagen" in p:
                    self.checkout_log("failed", (groups[0] if groups else p)[:80])
            m2 = re.search(r"Auto-Bestellen jetzt: (AUS|DRY|AN)", p)
            if m2:
                self.mode = {"AUS": "0", "DRY": "dry", "AN": "1"}[m2.group(1)]
            self.task("System" if pat.startswith(("⚙", "Cart-Fenster", "bigbang", "Discord", "Start", "🔑", "⚠️ Task", "📄", "🗂", "🧹", "🔥", "⚡ (Light", "🔄")) else who,
                      (msg.format(*(groups or [""])) if msg else p), color)
            self._refresh()
            return


if __name__ == "__main__":
    Huncho().run()
