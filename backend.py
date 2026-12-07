"""Backend-Runner für den Bot: headless Worker-Pool, Task-Queue, Proxy pro Task, HTTP-API.

Warum: Bisher hing der Checkout am Monitor-Browser-Thread – ein Task blockierte die Überwachung,
es gab genau ein Chrome-Fenster und nur einen Account. Hier läuft alles im Hintergrund:

  * jeder Worker = eigener Thread + eigene Playwright-Instanz + eigener Browser-Kontext
  * ein Worker pro Account (eigenes Profil-Verzeichnis, Cookies bleiben erhalten)
  * Proxy pro Task (http/https/socks5, mit oder ohne Login) – gesetzt am Kontext, nicht global
  * Queue: Restocks laufen sofort, wenn ein Worker frei ist; sonst warten sie
  * Bilder/Fonts/Media/Tracker werden geblockt → Seiten laden schneller
  * Ergebnisse gehen in Log, Discord und backend-tasks.jsonl

Start (normaler Betrieb, Monitor schiebt Tasks rein):
    python3 monitor.py --backend --sites sites_hifi.json

Nur API (Tasks kommen von außen):
    python3 backend.py --api-port 8770

Task von außen einreihen:
    curl -s -X POST localhost:8770/tasks -H 'Content-Type: application/json' \
         -d '{"code":"B1166895","url":"https://www.hifi.lu/de/p/B1166895-...","api":"hifi",
              "checkout":"dry","profil":"konto1@example.com","proxy":"http://user:pw@host:8000"}'

Status:  curl -s localhost:8770/tasks
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import queue
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

BASE = Path(__file__).parent
TASK_LOG = BASE / "backend-tasks.jsonl"

HEADLESS = os.getenv("BB_HEADLESS", "1") != "0"      # Standard: Hintergrund. BB_HEADLESS=0 zeigt die Fenster
WORKERS = max(1, int(os.getenv("BB_WORKERS", "3")))
BLOCK_RESOURCES = os.getenv("BB_BLOCK_RESOURCES", "1") != "0"
CTX_CACHE = max(1, int(os.getenv("BB_CTX_CACHE", "3")))   # Kontexte je Worker, die offen bleiben (Login bleibt warm)
API_TOKEN = os.getenv("BB_API_TOKEN", "")
API_PORT = int(os.getenv("BB_API_PORT", "8770"))
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# Ressourcen, die für Bestand/Checkout nichts bringen – spart pro Seitenaufbau Zeit und Traffic
BLOCK_TYPES = {"image", "font", "media"}
BLOCK_HOSTS = ("iadvize", "wisepops", "google-analytics", "googletagmanager", "doubleclick", "facebook.net",
               "hotjar", "clarity.ms", "criteo", "tiktok", "bat.bing", "pinterest", "snapchat",
               "youtube.com/embed", "cookiebot", "usercentrics", "trustcommander", "onetrust")

STATES = ("queued", "running", "done", "failed", "cancelled")


# ------------------------------------------------------------------ Proxy
def parse_proxy(raw):
    """'http://user:pw@host:8000' | 'host:8000' | 'socks5://host:1080' → Playwright-proxy-dict oder None."""
    raw = (raw or "").strip()
    if not raw or raw.lower() in ("-", "none", "direct", "aus"):
        return None
    if "://" not in raw:
        raw = "http://" + raw
    u = urlparse(raw)
    if not u.hostname:
        return None
    p = {"server": f"{u.scheme}://{u.hostname}:{u.port or (1080 if u.scheme.startswith('socks') else 8000)}"}
    if u.username:
        p["username"] = u.username
    if u.password:
        p["password"] = u.password
    return p


def proxy_label(raw):
    p = parse_proxy(raw)
    if not p:
        return "direct"
    return p["server"].split("://")[-1]


def proxy_alive(raw, timeout=8):
    """Kurzer Vortest: Proxy erreichbar? Spart den ganzen Checkout-Versuch bei totem Proxy."""
    p = parse_proxy(raw)
    if not p:
        return True
    import urllib.request
    auth = f"{p.get('username', '')}:{p.get('password', '')}@" if p.get("username") else ""
    url = f"{p['server'].split('://')[0]}://{auth}{p['server'].split('://')[-1]}"
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": url, "https": url}))
        op.open("https://www.hifi.lu/de/", timeout=timeout).read(64)
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ Task
@dataclass
class Task:
    site: dict
    profil: str = ""
    proxy: str = ""
    mode: str = "dry"
    priority: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "queued"
    created: float = field(default_factory=time.time)
    started: float = 0.0
    finished: float = 0.0
    worker: str = ""
    result: str = ""
    detail: str = ""

    @property
    def code(self):
        return str(self.site.get("code") or "")

    @property
    def name(self):
        return self.site.get("name") or self.code

    def public(self):
        d = asdict(self)
        d.pop("site", None)
        d.update(code=self.code, name=self.name, url=self.site.get("url", ""),
                 api=self.site.get("api", ""), proxy=proxy_label(self.proxy))
        return d


class Pool:
    """Worker-Pool mit Queue. Ein Worker pro Account, damit sich Sitzungen nicht überschreiben."""

    def __init__(self, workers=WORKERS, headless=HEADLESS, log=print, notify=None):
        self.n = max(1, int(workers))
        self.headless = headless
        self.log = log
        self.notify = notify or (lambda **kw: None)
        self.q: queue.PriorityQueue = queue.PriorityQueue()   # (Priorität, Reihenfolge, Task)
        self._seq = 0
        self.tasks: dict[str, Task] = {}
        self.lock = threading.Lock()
        self.account_locks: dict[str, threading.Lock] = {}
        self.workers: list[Worker] = []
        self.stopping = threading.Event()
        self.started = time.time()
        self.done = 0
        self.failed = 0

    # ---- Queue
    def submit(self, site, profil="", proxy="", mode=None, priority=None):
        t = Task(site=dict(site), profil=(profil or site.get("profil") or "").strip(),
                 proxy=(proxy or site.get("proxy") or "").strip(),
                 mode=str(mode or site.get("checkout") or "dry"),
                 priority=bool(site.get("priority") if priority is None else priority))
        with self.lock:
            self.tasks[t.id] = t
            self._seq += 1
            seq = self._seq
        self.q.put((0 if t.priority else 1, seq, t))
        self.log(f"  📥 Task {t.id} eingereiht: {t.name} [{t.mode}] · Account {t.profil or 'Standard'} · "
                 f"Proxy {proxy_label(t.proxy)}")
        return t

    def warmup(self, sites):
        """Login/Warenkorb-Vorbereitung je Account – läuft als normaler Task im Worker."""
        for s in sites:
            t = self.submit(s, s.get("profil", ""), s.get("proxy", ""), "dry")
            t.site["_warmup"] = True
        return len(sites)

    def cancel(self, tid):
        with self.lock:
            t = self.tasks.get(tid)
            if not t or t.status != "queued":
                return False
            t.status = "cancelled"
            t.finished = time.time()
            return True

    def snapshot(self):
        with self.lock:
            return [t.public() for t in sorted(self.tasks.values(), key=lambda x: x.created, reverse=True)]

    def stats(self):
        with self.lock:
            c = {s: 0 for s in STATES}
            for t in self.tasks.values():
                c[t.status] = c.get(t.status, 0) + 1
        return {"workers": self.n, "queued": self.q.qsize(), "uptime": round(time.time() - self.started),
                "done": self.done, "failed": self.failed, **c}

    def account_lock(self, profil):
        key = (profil or "").strip().lower()
        with self.lock:
            return self.account_locks.setdefault(key, threading.Lock())

    # ---- Lauf
    def start(self):
        for i in range(self.n):
            w = Worker(self, f"w{i + 1}")
            self.workers.append(w)
            w.start()
        self.log(f"  🧵 Backend-Pool: {self.n} Worker, headless={self.headless}, "
                 f"Ressourcen-Blocking={'an' if BLOCK_RESOURCES else 'aus'}")
        return self

    def stop(self):
        self.stopping.set()
        for _ in self.workers:
            self.q.put((2, 0, None))
        for w in self.workers:
            w.join(timeout=20)
        for w in self.workers:
            w.close_all()

    def _record(self, t: Task, res: dict):
        t.result = res.get("result", "")
        t.detail = res.get("detail", "")
        t.finished = time.time()
        t.status = "done" if t.result in ("ordered", "dry", "blocked", "soldout") else "failed"
        if t.status == "done":
            self.done += 1
        else:
            self.failed += 1
        row = {**t.public(), "total": res.get("total"), "pay": res.get("pay"), "day": res.get("day"),
               "t_cart": res.get("t_cart"), "t_ready": res.get("t_ready"), "t_pay": res.get("t_pay"),
               "pay_url": res.get("pay_url"), "ts": datetime.now().isoformat(timespec="seconds")}
        try:
            with open(TASK_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass


class Worker(threading.Thread):
    """Ein Thread = eine Playwright-Instanz = ein Browser-Kontext pro (Account, Proxy)."""

    def __init__(self, pool: Pool, name: str):
        super().__init__(name=f"bb-{name}", daemon=True)
        self.pool, self.wid = pool, name
        self._pw = None
        self._ctx = None
        self._key = ("", "")   # (Account, Proxy) des aktuellen Kontexts
        self._cache: dict = {}      # (Account, Proxy) → offener Kontext (LRU, damit Login warm bleibt)
        self._order: list = []
        self._pages: list = []      # offene Zahlungsseiten (bleiben offen)
        self.log = pool.log

    # ---- Browser
    def _ensure_ctx(self, profil, proxy):
        key = ((profil or "").strip().lower(), proxy_label(proxy))
        if self._ctx is not None and self._key == key:
            return self._ctx
        cached = self._cache.get(key)
        if cached is not None:
            try:
                if cached.pages is not None:
                    self._ctx, self._key = cached, key
                    self.log(f"  ♻️ {self.wid}: Kontext {key[0] or 'Standard'} wiederverwendet (Login bleibt)")
                    return self._ctx
            except Exception:  # noqa: BLE001
                self._cache.pop(key, None)
        self.close()
        if self._pw is None:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
        import autocart
        prof_dir = autocart._profile_dir(profil)
        prof_dir.mkdir(parents=True, exist_ok=True)
        for f in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            try:
                (prof_dir / f).unlink()
            except OSError:
                pass
        kw = dict(user_data_dir=str(prof_dir), headless=self.pool.headless, locale="de-LU",
                  viewport={"width": 1366, "height": 900}, user_agent=UA,
                  args=["--disable-blink-features=AutomationControlled", "--no-first-run",
                        "--no-default-browser-check", "--disable-dev-shm-usage"])
        px = parse_proxy(proxy)
        if px:
            kw["proxy"] = px
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(channel="chrome", **kw)
        except Exception:  # kein Chrome installiert → mitgeliefertes Chromium
            self._ctx = self._pw.chromium.launch_persistent_context(**kw)
        if BLOCK_RESOURCES:
            self._ctx.route("**/*", self._route)
        self._key = key
        self._cache[key] = self._ctx
        self._order.append(key)
        while len(self._order) > CTX_CACHE:   # ältesten Kontext schließen, damit RAM nicht vollläuft
            old = self._order.pop(0)
            if old == key:
                continue
            c = self._cache.pop(old, None)
            try:
                if c is not None:
                    c.close()
            except Exception:  # noqa: BLE001
                pass
        self.log(f"  🧭 {self.wid}: Kontext {prof_dir.name} · Proxy {proxy_label(proxy)} · "
                 f"{'headless' if self.pool.headless else 'sichtbar'}")
        return self._ctx

    @staticmethod
    def _route(route):
        try:
            req = route.request
            if req.resource_type in BLOCK_TYPES or any(h in req.url for h in BLOCK_HOSTS):
                return route.abort()
        except Exception:  # noqa: BLE001
            pass
        return route.continue_()

    def get_ctx(self):
        """Kontext des Workers – wird bei Bedarf mit dem zuletzt benutzten (Account, Proxy) aufgebaut."""
        if self._ctx is None and self._key is not None:
            self._ensure_ctx(*self._key)
        return self._ctx

    def page(self):
        ctx = self.get_ctx()
        for p in ctx.pages:
            if not p.is_closed() and p not in self._pages:
                return p
        return ctx.new_page()

    def close(self):
        """Aktuellen Kontext schließen und aus dem Cache nehmen (kaputt/fertig)."""
        try:
            if self._ctx is not None:
                self._ctx.close()
        except Exception:  # noqa: BLE001
            pass
        if self._key:
            self._cache.pop(self._key, None)
            if self._key in self._order:
                self._order.remove(self._key)
        self._ctx, self._pages = None, []   # _key bleibt: get_ctx() baut denselben Account/Proxy wieder auf

    def close_all(self):
        """Worker-Ende: alle gecachten Kontexte und Playwright schließen."""
        for c in list(self._cache.values()):
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
        self._cache.clear()
        self._order.clear()
        self._ctx, self._pages = None, []
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self._pw = None

    # ---- Loop
    def run(self):
        while not self.pool.stopping.is_set():
            try:
                _, _, t = self.pool.q.get(timeout=1.0)
            except queue.Empty:
                continue
            if t is None:
                break
            if t.status == "cancelled":
                continue
            self._run_task(t)

    def _run_task(self, t: Task):
        lock = self.pool.account_lock(t.profil)
        if not lock.acquire(timeout=600):
            t.status, t.detail = "failed", "Account belegt"
            return
        try:
            t.status, t.started, t.worker = "running", time.time(), self.wid
            t.site["profil"], t.site["proxy"] = t.profil, t.proxy   # shopcheckout liest Account/Proxy aus dem Task
            self.log(f"  ▶ {self.wid} startet {t.id}: {t.name} [{t.mode}] · Account {t.profil or 'Standard'}")
            if t.proxy and not proxy_alive(t.proxy):
                self.pool._record(t, {"result": "failed", "detail": f"Proxy nicht erreichbar ({proxy_label(t.proxy)})"})
                self.log(f"  ⏹ {self.wid} fertig {t.id}: failed – Proxy nicht erreichbar")
                return
            self._ensure_ctx(t.profil, t.proxy)
            import shopcheckout
            if t.site.get("_warmup"):
                shopcheckout.startup([t.site], self.get_ctx, self.log, self.pool.notify)
                self.pool._record(t, {"result": "dry", "detail": "Warm-up"})
                return
            res = shopcheckout.trigger(t.site, None, self.get_ctx, self.log, self.pool.notify) or {
                "result": "failed", "detail": "kein Ergebnis"}
            if res.get("result") == "ordered" and self.get_ctx().pages:
                self._pages.append(self.get_ctx().pages[-1])
            self.pool._record(t, res)
            self.log(f"  ⏹ {self.wid} fertig {t.id}: {res.get('result')} – {res.get('detail', '')[:120]}")
        except Exception as e:  # noqa: BLE001
            self.pool._record(t, {"result": "failed", "detail": f"{type(e).__name__}: {str(e).splitlines()[0][:160]}"})
            self.log(f"  ❌ {self.wid} {t.id}: {traceback.format_exc(limit=2).splitlines()[-1][:200]}")
            self.close()   # kaputten Kontext wegwerfen, nächster Task baut neu auf
        finally:
            lock.release()


# ------------------------------------------------------------------ Task-Dateien
def load_sites(path):
    """JSON-Liste oder CSV (Trenner ';') → Liste von Site-Dicts. CSV-Spalten wie tasks.py."""
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"Task-Datei fehlt: {p}")
    if p.suffix.lower() == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else data.get("sites", [])
    out = []
    with open(p, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f, delimiter=";"):
            row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            if not row.get("url"):
                continue
            out.append({"name": row.get("name") or row.get("url"), "url": row["url"], "code": row.get("code", ""),
                        "api": row.get("api") or "hifi", "checkout": row.get("checkout") or "dry",
                        "qty": int(row.get("qty") or 1), "max_total": float(row.get("max_total") or 0),
                        "max_orders": int(row.get("max_orders") or 1), "zahlung": row.get("zahlung", ""),
                        "profil": row.get("profil", ""), "proxy": row.get("proxy", ""),
                        "login": row.get("login", "").lower() not in ("0", "false", "nein", "no"),
                        "priority": row.get("priority", "").lower() in ("1", "true", "ja", "yes")})
    return out


# ------------------------------------------------------------------ HTTP-API
class Api(BaseHTTPRequestHandler):
    pool: Pool = None

    def log_message(self, *a):  # noqa: D401
        pass

    def _auth(self):
        if not API_TOKEN:
            return True
        tok = self.headers.get("X-Auth-Token") or (parse_qs(urlparse(self.path).query).get("token") or [""])[0]
        return tok == API_TOKEN

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._auth():
            return self._send(401, {"error": "token"})
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/health":
            return self._send(200, {"ok": True, **self.pool.stats()})
        if path == "/tasks":
            return self._send(200, {"tasks": self.pool.snapshot()[:200]})
        if path.startswith("/tasks/"):
            t = self.pool.tasks.get(path.split("/")[-1])
            return self._send(200, t.public()) if t else self._send(404, {"error": "unbekannt"})
        return self._send(404, {"error": "unbekannt"})

    def do_POST(self):
        if not self._auth():
            return self._send(401, {"error": "token"})
        path = urlparse(self.path).path.rstrip("/")
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "JSON kaputt"})
        if path == "/tasks":
            ids = []
            for it in (body if isinstance(body, list) else [body]):
                if not it.get("url"):
                    continue
                ids.append(self.pool.submit(it, it.get("profil", ""), it.get("proxy", ""), it.get("checkout")).id)
            return self._send(202, {"queued": ids})
        if path.startswith("/tasks/") and path.endswith("/cancel"):
            return self._send(200, {"cancelled": self.pool.cancel(path.split("/")[-2])})
        return self._send(404, {"error": "unbekannt"})


def serve_api(pool, port=API_PORT):
    Api.pool = pool
    srv = ThreadingHTTPServer(("127.0.0.1", port), Api)
    threading.Thread(target=srv.serve_forever, daemon=True, name="bb-api").start()
    print(f"  🌐 API auf http://127.0.0.1:{port} (Token {'gesetzt' if API_TOKEN else 'aus'})")
    return srv


# ------------------------------------------------------------------ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="Backend-Runner (headless, Multi-Account, Proxy pro Task)")
    ap.add_argument("--tasks", help="JSON/CSV mit Tasks – werden eingereiht")
    ap.add_argument("--workers", type=int, default=WORKERS)
    ap.add_argument("--show", action="store_true", help="Fenster zeigen statt headless")
    ap.add_argument("--api-port", type=int, default=API_PORT)
    ap.add_argument("--no-api", action="store_true")
    ap.add_argument("--enqueue", action="append", help="Task als JSON einreihen (mehrfach angebbar)")
    ap.add_argument("--status", action="store_true", help="Queue-Status ausgeben und beenden")
    ap.add_argument("--wait", action="store_true", help="nach dem Einreihen auf Fertigstellung warten")
    ap.add_argument("--selftest", action="store_true", help="Pool/Proxy/API ohne Shop prüfen")
    a = ap.parse_args(argv)

    def log(msg):
        print(f"{datetime.now():%H:%M:%S} {msg}", flush=True)

    if a.selftest:
        return selftest(log)

    if a.status:
        import urllib.request
        try:
            print(urllib.request.urlopen(f"http://127.0.0.1:{a.api_port}/health", timeout=5).read().decode())
        except Exception as e:  # noqa: BLE001
            print(f"API nicht erreichbar: {e}")
        return 0

    pool = Pool(workers=a.workers, headless=not a.show, log=log)
    pool.start()
    if not a.no_api:
        serve_api(pool, a.api_port)

    if a.enqueue:
        ts = []
        for raw in a.enqueue:
            it = json.loads(raw)
            ts.append(pool.submit(it, it.get("profil", ""), it.get("proxy", ""), it.get("checkout")))
        if a.wait:
            while any(t.status in ("queued", "running") for t in ts):
                time.sleep(0.5)
            print(json.dumps([t.public() for t in ts], ensure_ascii=False, indent=1))
            pool.stop()
            return 0 if all(t.status == "done" for t in ts) else 1
        pool.stop()
        return 0

    if a.tasks:
        sites = load_sites(a.tasks)
        armed = [s for s in sites if str(s.get("checkout", "dry")) in ("dry", "1") and s.get("enabled", True)]
        log(f"  📋 {len(armed)} Task(s) aus {a.tasks}")
        for s in armed:
            pool.submit(s)
        if a.wait:
            while any(t.status in ("queued", "running") for t in pool.tasks.values()):
                time.sleep(0.5)
            pool.stop()
            return 0

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log("  ⏹ beende …")
        pool.stop()
    return 0


def selftest(log=print):
    """Prüft Pool, Account-Sperre, Priorität, Proxy-Parsing und API – ohne Shop/Browser."""
    import shopcheckout
    ok = True

    def check(name, cond):
        nonlocal ok
        ok = ok and bool(cond)
        log(f"  {'✅' if cond else '❌'} {name}")

    check("Proxy http+auth", parse_proxy("http://u:p@1.2.3.4:8000") == {"server": "http://1.2.3.4:8000", "username": "u", "password": "p"})
    check("Proxy ohne Schema", parse_proxy("1.2.3.4:9000") == {"server": "http://1.2.3.4:9000"})
    check("Proxy leer", parse_proxy("") is None)
    check("Proxy-Label ohne Passwort", proxy_label("http://u:p@1.2.3.4:8000") == "1.2.3.4:8000")

    Worker._ensure_ctx = lambda self, profil, proxy: None   # kein Chrome im Test
    globals()["proxy_alive"] = lambda raw, timeout=8: True   # kein Netz im Test
    running, peak, seen = {}, {}, []

    def fake_trigger(site, page, get_ctx, logf, notify):
        acc = site.get("profil", "")
        running[acc] = running.get(acc, 0) + 1
        peak[acc] = max(peak.get(acc, 0), running[acc])
        seen.append(site["name"])
        time.sleep(0.4)
        running[acc] -= 1
        return {"result": "dry", "detail": "ok"}

    shopcheckout.trigger = fake_trigger
    pool = Pool(workers=3, headless=True, log=log).start()
    try:
        for i in range(3):
            pool.submit({"name": f"A{i}", "url": "https://x/1", "code": "1", "api": "hifi"}, "a@x.lu", "http://1.1.1.1:1")
        for i in range(2):
            pool.submit({"name": f"B{i}", "url": "https://x/2", "code": "2", "api": "hifi"}, f"b{i}@x.lu", "")
        time.sleep(0.15)   # Worker belegen, damit die Priorität greifen kann
        pool.submit({"name": "N", "url": "https://x/3", "code": "3", "api": "hifi"}, "n@x.lu", "")
        pool.submit({"name": "P", "url": "https://x/4", "code": "4", "api": "hifi", "priority": True}, "p@x.lu", "")
        deadline = time.time() + 30
        while time.time() < deadline and any(t.status in ("queued", "running") for t in pool.tasks.values()):
            time.sleep(0.1)
        check("alle Tasks abgearbeitet", all(t.status == "done" for t in pool.tasks.values()))
        check("gleicher Account nie parallel", peak.get("a@x.lu", 0) == 1)
        check("verschiedene Accounts parallel", peak.get("b0@x.lu", 0) >= 1 and len(peak) >= 4)
        check("Priorität vor normaler Warteschlange", seen.index("P") < seen.index("N"))
        check("Proxy am Task gespeichert", any(t.proxy == "http://1.1.1.1:1" for t in pool.tasks.values()))
        check("Task-Log geschrieben", TASK_LOG.exists())

        srv = serve_api(pool, 8791)
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:8791/tasks", data=json.dumps(
            {"name": "API", "url": "https://x/4", "code": "4", "api": "hifi", "profil": "d@x.lu"}).encode(),
            headers={"Content-Type": "application/json", **({"X-Token": API_TOKEN} if API_TOKEN else {})})
        check("API nimmt Task an", urllib.request.urlopen(req, timeout=5).status == 202)
        check("API /health", b"queued" in urllib.request.urlopen("http://127.0.0.1:8791/health", timeout=5).read())
        srv.shutdown()
    finally:
        pool.stop()
    log("  " + ("SELFTEST OK" if ok else "SELFTEST FEHLGESCHLAGEN"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
