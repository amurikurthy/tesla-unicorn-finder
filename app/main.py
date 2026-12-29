"""Tesla Unicorn Finder: the web page on one port, Claude's connector on another. A login proxy has to stand in front of both."""
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pages as P
import wants
from mcp import Connector
from service import DOMAIN, KEY_PATH, Service
from store import CantStart, Problem, Store, month
from vin import BadVin, clean

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = {"/static/style.css": "text/css; charset=utf-8", "/static/app.js": "text/javascript; charset=utf-8", "/static/icon.svg": "image/svg+xml"}
CSP = (f"default-src 'none'; style-src 'self' 'sha256-{base64.b64encode(hashlib.sha256(P.DARK.encode()).digest()).decode()}'; script-src 'self'; img-src 'self' https://static-assets.tesla.com; form-action 'self'; "
       "base-uri 'none'; frame-ancestors 'none'")


def read(name, default=""):
    try:
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return default


VERSION, BUILD = read("VERSION", "dev"), read("BUILD")
SHOWN = VERSION + (f" ({BUILD[:7]})" if BUILD else "")


def log(text):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + re.sub(r"[^\x20-\x7e]", "?", text), flush=True)


class Base(BaseHTTPRequestHandler):
    server_version, sys_version, protocol_version, timeout = "tesla-unicorn-finder", "", "HTTP/1.1", 30
    svc = None

    def log_message(self, fmt, *args):  # never the query string, a header or a body
        log(f"{self.command or '-'} {self.path.split('?')[0][:120] if hasattr(self, 'path') else '-'} {args[1] if len(args) > 1 else ''}")

    def send(self, code, body, ctype="application/json", headers=None):
        raw = json.dumps(body, ensure_ascii=False).encode() if isinstance(body, (dict, list)) else body.encode() if isinstance(body, str) else body
        self.send_response(code)
        for k, v in {"Content-Type": ctype, "Content-Length": str(len(raw)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                     "Referrer-Policy": "same-origin", "Content-Security-Policy": CSP, "X-Frame-Options": "DENY", **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def path_ok(self):
        """Exact, plain paths only. A path a proxy might read one way and this app another is refused."""
        raw = (self.requestline.split(" ") + [""])[1].split("?", 1)[0]  # as sent, before Python tidies it
        if len(self.path) > 4000 or not re.fullmatch(r"/[A-Za-z0-9/_.\-]*", raw) or ".." in raw or "//" in raw:
            self.close_connection = True
            self.send(400, {"error": "bad path"})
            return None
        return raw

    def body(self, limit):
        if self.headers.get("Transfer-Encoding"):
            raise Problem("That request can't be read.")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= limit:
            self.close_connection = True
            raise Problem("That request is too large.")
        return self.rfile.read(n)

    def one(self, name):
        """A header that must appear once. Two of the same is refused, since a proxy may have checked the other one."""
        got = self.headers.get_all(name) or []
        return got[0].strip() if len(got) == 1 else ""


class Web(Base):
    shown = False   # a form's one line is on this page, so its cookie goes with it

    def person(self):
        """Who the login proxy says this is. No name, no entry."""
        user, email, name = (self._text(self.one(h)) for h in ("Remote-User", "Remote-Email", "Remote-Name"))
        pid = f"user:{user.lower()}" if user else f"email:{email.lower()}" if email else None
        return pid and self.svc.store.person(pid[:200], name[:80], email[:200])

    def host(self):
        name = self.one("Host").lower().split(":")[0]
        return name if DOMAIN.fullmatch(name) else ""

    @staticmethod
    def _text(v):
        try:
            v = v.encode("latin-1").decode("utf-8")
        except (UnicodeDecodeError, UnicodeEncodeError):
            pass
        return re.sub(r"[\x00-\x1f\x7f]", "", v).strip()

    def me(self, who):
        return {**who, "accounts": self.svc.store.accounts(who["id"]), "csrf": self.svc.store.csrf(who["id"])}

    def html(self, code, page):
        once, self.shown = self.shown, False
        self.send(code, page, "text/html; charset=utf-8", {"Set-Cookie": "say=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"} if once else None)

    def extra(self, notice=None):
        self.svc.store.settings()
        return {"version": SHOWN, "notice": notice, "trouble": self.svc.store.trouble}

    def go(self, to, notice=None, kind="good"):
        """After a form: back to a page, with one line to show. The line travels in a short-lived cookie."""
        h = {"Location": to}
        if notice:
            h["Set-Cookie"] = "say=" + base64.urlsafe_b64encode(json.dumps([kind, notice[:400]]).encode()).decode() + "; Path=/; Max-Age=60; HttpOnly; SameSite=Lax"
        self.send(303, "", "text/plain", h)

    def said(self):
        m = re.search(r"(?:^|;\s*)say=([A-Za-z0-9_\-=]{1,900})", self.headers.get("Cookie") or "")
        try:
            kind, text = json.loads(base64.urlsafe_b64decode(m[1]))
            self.shown = True
            return ("bad" if kind == "bad" else "good", str(text)) if m else None
        except (ValueError, TypeError):
            return None

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path_ok()
        if not path:
            return
        if path == "/healthz":
            return self.send(200, {"ok": True, "version": VERSION})
        if path == KEY_PATH:  # open to anyone, so nothing about who is asking is read here
            pem = self.svc.store.tesla_key(self.host())
            return self.send(200, pem, "application/x-pem-file") if pem else self.send(404, {"error": "no key yet"})
        if path in STATIC:
            return self.send(200, open(os.path.join(HERE, path[1:]), "rb").read(), STATIC[path], {"Cache-Control": "no-cache"})
        who = self.person()
        if not who:
            return self.html(401, P.page("Sign-in needed", '<div class="empty"><h1>This site needs a login in front of it</h1><p>It opens once your login proxy, such as Pangolin, says who you are. '
                                         "A PIN or a shared link isn't enough, because each person's Tesla account is kept apart.</p></div>", version=SHOWN))
        q = {k: v[0] for k, v in urllib.parse.parse_qs(self.path.partition("?")[2]).items()}
        try:
            return self.get(path, q, who)
        except (Problem, BadVin) as e:
            if path.startswith("/api/"):
                return self.send(400, {"error": str(e)})
            return self.html(400, P.page("That didn't work", P.vin_box(q.get("vin", "")), self.me(who), **self.extra(("bad", str(e)))))

    def get(self, path, q, who):
        svc, me = self.svc, self.me(who)
        if path.startswith("/api/"):
            if path == "/api/me":
                return self.send(200, {"name": who["name"], "accounts": [{k: a[k] for k in ("id", "name", "left_cents", "lookups_left", "month")} for a in me["accounts"]]})
            if path == "/api/cars":
                return self.send(200, {"cars": svc.cars()})
            if path == "/api/found":
                return self.send(200, {"cars": svc.found(dismissed=q.get("dismissed") == "1", person=who["id"])})
            if path.startswith("/api/raw/"):
                return self.send(200, svc.raw(clean(path[9:])))
            if path.startswith("/api/cars/"):
                rep = svc.saved(clean(path[10:]))
                return self.send(200, rep) if rep else self.send(404, {"error": "This car hasn't been looked up yet."})
            return self.send(404, {"error": "not found"})
        notice = self.said()
        if path == "/car":
            return self.go("/car/" + svc.free_vin(q.get("vin", "")))
        kw = self.extra(notice)
        if path == "/":
            gone = q.get("dismissed") == "1"
            return self.html(200, P.found(me, svc.found(dismissed=gone, person=who["id"]), gone, svc.store.want_from(who["id"]) == "none", **kw))
        if path == "/cars":
            return self.html(200, P.looked_up(me, svc.cars(), svc.store.want(who["id"]), **kw))
        if path == "/preferences":
            return self.html(200, P.preferences(me, svc.store.want(who["id"]), svc.store.want_from(who["id"]), **kw))
        if path == "/answers":
            return self.html(200, P.answers(me, svc.store.answers(who["id"]), svc.unknowns(), **kw))
        if path.startswith("/raw/"):
            vin = svc.free_vin(path[5:])
            return self.html(200, P.raw(me, svc.raw(vin), svc.saved(vin)["title"], **kw))
        if path == "/accounts":
            return self.html(200, P.accounts(me, svc.store.accounts(), svc.store.connector(), time.strftime("%B %Y", time.strptime(month(), "%Y-%m")), svc.store.settings()["stop_at_cents"], self.host(), **kw))
        if path.startswith("/car/"):
            vin = svc.free_vin(path[5:])
            rep, ad = svc.saved(vin), (svc.found(vin, person=who["id"]) or [None])[0]
            return self.html(200, P.car(me, vin, rep, svc.free_facts(vin), ad, svc.check_out(vin, rep, who["id"]), svc.store.want(who["id"]), svc.raw(vin)["unknown"] if rep else None, **kw))
        return self.html(404, P.page("Not found", '<div class="empty"><h1>There\'s no page here</h1></div>', me, **kw))

    def do_POST(self):
        path = self.path_ok()
        if not path:
            return
        try:
            raw = self.body(1 << 16)
        except Problem as e:
            return self.send(413, {"error": str(e)})
        who = self.person()
        if not who:
            return self.send(401, {"error": "sign in first"})
        site, origin = self.headers.get("Sec-Fetch-Site"), self.headers.get("Origin")
        if site not in (None, "same-origin") or (origin and urllib.parse.urlsplit(origin).netloc.lower() != (self.headers.get("Host") or "").lower()):
            return self.send(403, {"error": "That came from another site, so it was ignored."})
        svc, pid = self.svc, who["id"]
        if path == "/api/lookup":
            try:
                if "application/json" not in (self.headers.get("Content-Type") or ""):
                    raise Problem("Send JSON.")
                b = json.loads(raw)
                rep, charged = svc.lookup(pid, b.get("vin"), b.get("account"), b.get("fresh") is True)
                return self.send(200, {"credit_used": charged, "car": rep})
            except (Problem, BadVin) as e:
                return self.send(400, {"error": str(e)})
            except (ValueError, AttributeError):
                return self.send(400, {"error": "That isn't valid JSON."})
        try:
            many = urllib.parse.parse_qs(raw.decode(), keep_blank_values=True)
        except (UnicodeDecodeError, ValueError):
            many = {}
        f = {k: v[0] for k, v in many.items()}
        if not hmac.compare_digest(f.get("csrf", "").encode(), svc.store.csrf(pid).encode()):
            return self.go("/", "That page was out of date. Try again.", "bad")
        back = "/accounts" if path.startswith(("/accounts", "/connector")) else {"/preferences": path, "/try-options": "/answers"}.get(path, "/")
        try:
            if path == "/lookup":
                back = "/car/" + svc.free_vin(f.get("vin"))
                _, charged = svc.lookup(pid, f.get("vin"), f.get("account"), f.get("fresh") == "1")
                return self.go(back, "Pulled from Tesla for $0.10 of credit, and saved for everyone." if charged else "Someone had already looked this car up, so nothing was spent.")
            if path == "/try-options":
                said, ok = svc.try_options(pid, f.get("vin"), f.get("account"))
                return self.go(back, said, "good" if ok else "bad")
            if path == "/preferences":
                want, wrong = wants.read(many, svc.store.want(pid))
                if wrong:
                    return self.html(400, P.preferences(self.me(who), want, "typed", **self.extra(("bad", " ".join(wrong) + " Nothing was saved yet."))))
                svc.store.save_want(pid, want)
                return self.go("/", "Saved. Cars are ranked by your list now.")
            if path == "/dismiss":
                svc.store.dismiss(clean(f.get("vin")), f.get("on") == "1")
                return self.go("/", "Dismissed." if f.get("on") == "1" else "It's back on the list.")
            if path == "/accounts/add":
                said = svc.add_account(pid, f.get("name", ""), f.get("client_id", ""), f.get("client_secret", ""))
                return self.go(back, said, "good" if "won't work" not in said else "bad")
            if path == "/accounts/register":
                return self.go(back, svc.register(pid, f.get("id"), f.get("address")))
            if path == "/accounts/remove":
                svc.remove_account(pid, f.get("id"))
                return self.go(back, "The account is removed, and its key is gone from this site.")
            if path == "/accounts/used":
                m = re.fullmatch(r"\$?(\d{1,4})(?:\.(\d{1,2}))?", f.get("used", "").strip())
                if not m:
                    raise Problem("Type an amount like 1.20.")
                svc.store.set_used(pid, f.get("id"), int(m[1]) * 100 + int((m[2] or "0").ljust(2, "0")))
                return self.go(back, "Corrected.")
            if path == "/connector":
                now, do = svc.store.connector().get("person"), f.get("do")
                if now not in (None, pid):
                    raise Problem("Someone else on this site is using the connector.")
                svc.store.set_connector(None if do == "off" else pid)
                return self.go(back, "Claude is off." if do == "off" else "Ready for Claude's next connection.")
        except (Problem, BadVin) as e:
            return self.go(back if not isinstance(e, BadVin) or path == "/try-options" else "/", str(e), "bad")
        return self.send(404, {"error": "not found"})


class Claude(Base):
    """Only /mcp lives here, so the connector's key can never open the web page."""
    tools = None

    def allowed(self):
        """The person whose accounts Claude may use, or None after an answer was sent. The proxy checks the key first; this checks it again."""
        sent, conf = self.one("Authorization"), self.svc.store.connector()
        if not re.fullmatch(r"Basic\s+[A-Za-z0-9+/=]{16,}", sent, re.I):
            self.send(401, {"error": "No key arrived. Send Authorization: Basic followed by the base64 of username:password."})
        elif not conf.get("person"):
            self.send(403, {"error": "Claude's connector is off. Turn it on under Accounts on the site."})
        else:
            got = hashlib.sha256(sent.split(None, 1)[1].encode()).hexdigest()
            if not conf.get("key"):
                self.svc.store.set_connector(conf["person"], got, time.strftime("%Y-%m-%d"))
                return conf["person"]
            if hmac.compare_digest(conf["key"], got):
                return conf["person"]
            self.send(403, {"error": "This key isn't the one the site knows. If it was changed on purpose, press I changed the key under Accounts."})
        return None

    def do_GET(self):
        path = self.path_ok()
        if path == "/healthz":
            return self.send(200, {"ok": True, "version": VERSION})
        if path == "/mcp":
            return self.send(405, {"error": "use POST"}, headers={"Allow": "POST"})
        if path:
            self.send(404, {"error": "not found"})

    do_HEAD = do_DELETE = do_GET

    def do_POST(self):
        path = self.path_ok()
        if not path:
            return
        host = urllib.parse.urlsplit(self.headers.get("Origin") or "").hostname
        who = None
        if path != "/mcp":
            self.send(404, {"error": "not found"}, headers={"Connection": "close"})
        elif host not in (None, "claude.ai", "claude.com") or "application/json" not in (self.headers.get("Content-Type") or ""):
            self.send(403, {"error": "not allowed"}, headers={"Connection": "close"})
        else:
            who = self.allowed()
        if not who:  # nothing of the body is read before the key is checked
            self.close_connection = True
            return
        try:
            raw = self.body(1 << 20)
        except Problem as e:
            return self.send(413, {"error": str(e)})
        try:
            msg = json.loads(raw)
        except (ValueError, RecursionError):
            return self.send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
        out = [r for r in (self.tools.handle(m, who) for m in msg[:20]) if r] if isinstance(msg, list) else self.tools.handle(msg, who)
        return self.send(200, out) if out else self.send(202, "", "text/plain")


def broken(text):
    """What both ports answer when the saved data can't be used, instead of restarting over and over."""
    class Broken(Base):
        def do_GET(self):
            self.close_connection = True
            self.send(503, P.page("Can't start", f'<div class="empty"><h1>The site can\'t start</h1><p>{P.e(text)}</p></div>', version=SHOWN), "text/html; charset=utf-8")
        do_POST = do_HEAD = do_DELETE = do_GET
    return Broken


class Server(ThreadingHTTPServer):
    daemon_threads, request_queue_size = True, 64

    def handle_error(self, request, client_address):
        log(f"a request failed: {type(sys.exc_info()[1]).__name__}")


def drop_root(*folders):
    """Fix the mounted folders' owner, then stop being root."""
    if os.getuid() != 0 or not os.environ.get("UNICORN_FINDER_UID"):
        return
    uid = int(os.environ["UNICORN_FINDER_UID"])
    for top in folders:
        os.makedirs(top, exist_ok=True)
        for base, dirs, files in os.walk(top):
            for p in [base] + [os.path.join(base, f) for f in files]:
                os.chown(p, uid, uid, follow_symlinks=False)
    os.setgroups([])
    os.setgid(uid)
    os.setuid(uid)


def start(config="/config", data="/data", get=None):
    try:
        store = Store(config, data)
    except CantStart as e:
        log(f"CAN'T START: {e}")
        cfg = {"web_port": 8080, "connector_port": 8081}
        try:
            with open(os.path.join(config, "config.json"), encoding="utf-8") as f:
                raw = json.load(f)
            cfg.update({k: raw[k] for k in cfg if k in raw})
        except (OSError, ValueError, TypeError):
            pass
        web = claude = broken(str(e))
    else:
        cfg, svc = store.cfg, Service(store, **({"get": get} if get else {}))
        web = type("Web", (Web,), {"svc": svc})
        claude = type("Claude", (Claude,), {"svc": svc, "tools": Connector(svc, VERSION)})
    servers = [Server(("0.0.0.0", cfg["web_port"]), web), Server(("0.0.0.0", cfg["connector_port"]), claude)]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    log(f"Tesla Unicorn Finder {SHOWN}: web page on port {cfg['web_port']}, Claude's connector on port {cfg['connector_port']}/mcp")
    return servers


if __name__ == "__main__":
    if sys.argv[1:] == ["health"]:
        import urllib.request
        try:
            with open("/config/config.json", encoding="utf-8") as f:
                port = json.load(f).get("web_port", 8080)
        except (OSError, ValueError):
            port = 8080
        sys.exit(0 if urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=4).status == 200 else 1)
    drop_root("/config", "/data")
    import signal
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    start()
    stop.wait()
