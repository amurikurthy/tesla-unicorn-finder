"""Tesla Unicorn Finder: the web page, and Claude's connector at /mcp. A login proxy has to stand in front of both."""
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
from mcp import Connector
from service import REASONS, Service
from store import CantStart, Problem, Store

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = {"/static/style.css": "text/css; charset=utf-8", "/static/app.js": "text/javascript; charset=utf-8", "/static/icon.svg": "image/svg+xml"}
CSP = (f"default-src 'none'; connect-src 'self'; style-src 'self' 'sha256-{base64.b64encode(hashlib.sha256(P.DARK.encode()).digest()).decode()}'; script-src 'self'; img-src 'self'; form-action 'self'; "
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
            for x in v if isinstance(v, list) else [v]:
                self.send_header(k, x)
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


class Claude:
    """What /mcp does. It goes by its own key, and nobody is let in for being signed in."""
    tools = None

    def allowed(self):
        """The person who let Claude in, or None after an answer was sent. The proxy checks the key first; this checks it again."""
        sent, conf = self.one("Authorization"), self.svc.store.connector()
        if not re.fullmatch(r"Basic\s+[A-Za-z0-9+/=]{16,}", sent, re.I):
            self.send(401, {"error": "No key arrived. Send Authorization: Basic followed by the base64 of username:password."})
        elif not conf.get("person"):
            self.send(403, {"error": "Claude's connector is off. Turn it on under Claude on the site."})
        else:
            got = hashlib.sha256(sent.split(None, 1)[1].encode()).hexdigest()
            if not conf.get("key") and (self.headers.get("Remote-User") or self.headers.get("Remote-Email")):
                self.send(403, {"error": "This came through someone's login, not with the proxy's own key, so it wasn't remembered as Claude's key."})
                return None  # the proxy names nobody when the key itself was right
            if not conf.get("key"):
                self.svc.store.set_connector(conf["person"], got, time.strftime("%Y-%m-%d"))
                return conf["person"]
            if hmac.compare_digest(conf["key"], got):
                return conf["person"]
            self.send(403, {"error": "This key isn't the one the site knows. If it was changed on purpose, press I changed the key under Claude on the site."})
        return None

    def mcp(self):
        host = urllib.parse.urlsplit(self.headers.get("Origin") or "").hostname
        who = None
        if host not in (None, "claude.ai", "claude.com") or "application/json" not in (self.headers.get("Content-Type") or ""):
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


class Web(Claude, Base):
    shown = False   # a form's one line is on this page, so its cookie goes with it

    def keyed(self):
        """Claude's key opens /mcp and nothing else. The proxy lets that key through to every path, so a page asked for with any key is refused here."""
        if self.headers.get_all("Authorization") is None:
            return False
        self.close_connection = True
        self.send(403, {"error": "A key only opens /mcp. Open the page with your login instead."})
        return True

    def person(self):
        """Who the login proxy says this is. No name, no entry."""
        user, email, name = (self._text(self.one(h)) for h in ("Remote-User", "Remote-Email", "Remote-Name"))
        pid = f"user:{user.lower()}" if user else f"email:{email.lower()}" if email else None
        return pid and self.svc.store.person(pid[:200], name[:80], email[:200])

    @staticmethod
    def _text(v):
        try:
            v = v.encode("latin-1").decode("utf-8")
        except (UnicodeDecodeError, UnicodeEncodeError):
            pass
        return re.sub(r"[\x00-\x1f\x7f]", "", v).strip()

    def me(self, who):
        return {**who, "csrf": self.svc.store.csrf(who["id"])}

    def html(self, code, page, *cookies):
        once, self.shown = self.shown, False
        self.send(code, page, "text/html; charset=utf-8", {"Set-Cookie": ["say=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"] * once + list(cookies)})

    def view(self, asked):
        """Table or cards, and a cookie to keep the choice in this browser."""
        if asked in P.VIEWS:
            return asked, [f"view={asked}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"]
        m = re.search(r"(?:^|;\s*)view=(\w+)", self.headers.get("Cookie") or "")
        return (m[1] if m and m[1] in P.VIEWS else P.VIEWS[0]), []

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

    do_DELETE = do_HEAD  # a client ending a session, which /mcp doesn't have

    def do_GET(self):
        path = self.path_ok()
        if not path:
            return
        if path == "/healthz":
            return self.send(200, {"ok": True, "version": VERSION})
        if path in STATIC:
            return self.send(200, open(os.path.join(HERE, path[1:]), "rb").read(), STATIC[path], {"Cache-Control": "no-cache"})
        if path == "/mcp":
            return self.send(405, {"error": "use POST"}, headers={"Allow": "POST"})
        if self.keyed():
            return
        who = self.person()
        if not who:
            return self.html(401, P.page("Sign-in needed", '<div class="empty"><h1>This site needs a login in front of it</h1><p>It opens once your login proxy, such as Pangolin, says who you are. '
                                         "A PIN or a shared link isn't enough, because those don't say who someone is.</p></div>", version=SHOWN))
        q = {k: v[0] for k, v in urllib.parse.parse_qs(self.path.partition("?")[2]).items()}
        svc, me = self.svc, self.me(who)
        if path == "/api/found":
            return self.send(200, {"cars": svc.found()})
        if path.startswith("/api/"):
            return self.send(404, {"error": "not found"})
        notice = self.said()
        kw = self.extra(notice)
        if path == "/":
            view, keep = self.view(q.get("view"))
            return self.html(200, P.found(me, svc.found(), view, bool(svc.store.connector().get("person")), **kw), *keep)
        if path == "/connector":
            return self.html(200, P.claude(me, svc.store.connector(), **kw))
        return self.html(404, P.page("Not found", '<div class="empty"><h1>There\'s no page here</h1></div>', me, **kw))

    def do_POST(self):
        path = self.path_ok()
        if not path:
            return
        if path == "/mcp":
            return self.mcp()
        if self.keyed():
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
        try:
            many = urllib.parse.parse_qs(raw.decode(), keep_blank_values=True)
        except (UnicodeDecodeError, ValueError):
            many = {}
        f = {k: v[0] for k, v in many.items()}
        if not hmac.compare_digest(f.get("csrf", "").encode(), svc.store.csrf(pid).encode()):
            return self.send(409, {"problem": "That page was out of date. Reload it and try again."}) if path in ("/answer", "/note") else self.go("/", "That page was out of date. Try again.", "bad")
        num = lambda k: int(f[k]) if re.fullmatch(r"\d{1,12}", f.get(k, "")) else 0
        back = path if path == "/connector" else f"/#c{num('car')}" if num("car") else "/"
        try:
            if path == "/answer":  # interested or not, saved without leaving the page
                try:
                    if f.get("answer") not in ("yes", "no", ""):
                        raise Problem("Pick interested or not interested.")
                    svc.store.answer(num("car"), f["answer"] or None, [x for x in many.get("reasons", []) if x in REASONS], P.words(f.get("words"), 300) or None)
                    return self.send(200, {"say": P.verdict(svc.store.found(cid=num("car"))[0])})
                except Problem as e:
                    return self.send(400, {"problem": str(e)})
            if path == "/note":
                try:
                    memo = re.sub(r"[^\S\n]+", " ", re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", " ", f.get("memo", "").replace("\r\n", "\n"))).strip()[:2000]
                    svc.store.note(num("car"), memo)
                    return self.send(200, {"memo": memo})
                except Problem as e:
                    return self.send(400, {"problem": str(e)})
            if path == "/edit":
                if f.get("do") == "back":
                    svc.store.hand_back(num("car"))
                    return self.go(back, "This car shows what the ad says again.")
                cid, say = svc.edit(num("car"), f)
                return self.go(f"/#c{cid}", say)
            if path == "/same":
                cid = svc.store.settle(num("car"), num("other"), f.get("do") == "same")
                return self.go(f"/#c{cid}", "Those two are one car now, with both ads." if f.get("do") == "same" else "Noted. They stay two cars.")
            if path == "/connector":
                now, do = svc.store.connector().get("person"), f.get("do")
                if now not in (None, pid):
                    raise Problem("Someone else on this site is using the connector.")
                svc.store.set_connector(None if do == "off" else pid)
                return self.go(back, "Claude is off." if do == "off" else "Ready for Claude's next connection.")
        except Problem as e:
            return self.go(back, str(e), "bad")
        return self.send(404, {"error": "not found"})


def broken(text):
    """What the site answers when the saved data can't be used, instead of restarting over and over."""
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


def start(config="/config", data="/data"):
    try:
        store = Store(config, data)
    except CantStart as e:
        log(f"CAN'T START: {e}")
        port = 8080
        try:
            with open(os.path.join(config, "config.json"), encoding="utf-8") as f:
                port = int(json.load(f).get("web_port", port))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        web = broken(str(e))
    else:
        port, svc = store.cfg["web_port"], Service(store)
        web = type("Web", (Web,), {"svc": svc, "tools": Connector(svc, VERSION)})
    server = Server(("0.0.0.0", port), web)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"Tesla Unicorn Finder {SHOWN}: the page is on port {port}, and Claude's connector is at /mcp")
    return server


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
