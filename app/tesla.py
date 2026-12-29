"""Tesla's documented vehicle specs call, with one person's own app credentials."""
import base64
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

AUTH_URL = "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token"
API_URL = "https://fleet-api.prd.na.vn.cloud.tesla.com"
AGENT = "unicorn-finder/1.0"


class TeslaError(Exception):
    """kind: refused, key or scope (nothing charged), none (no record, nothing charged), unclear (may have been charged)."""
    def __init__(self, kind, text):
        super().__init__(text)
        self.kind = kind


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


SPECS, OPTIONS = "openid vehicle_specs", "openid vehicle_device_data"
NEEDS = {SPECS: "Vehicle Specs", OPTIONS: "Vehicle Information"}     # the permission each sign-in asks for, by Tesla's name for it
_seen = threading.local()
_opener = urllib.request.build_opener(_NoRedirect)


def http(method, url, headers=None, form=None, timeout=30, js=None):
    """(status, parsed body, or plain text when it isn't JSON). Raises OSError when there was no answer. Never follows a redirect."""
    data = urllib.parse.urlencode(form).encode() if form is not None else json.dumps(js).encode() if js is not None else None
    if js is not None:
        headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": AGENT, "Accept": "application/json", **(headers or {})})
    try:
        with _opener.open(req, timeout=timeout) as r:
            status, raw, _seen.txid = r.status, r.read(4 << 20), r.headers.get("x-txid")
    except urllib.error.HTTPError as e:
        status, raw, _seen.txid = e.code, e.read(1 << 16), e.headers.get("x-txid")
    try:
        return status, json.loads(raw or b"null")
    except ValueError:
        return status, raw[:20000].decode("utf-8", "replace")


def _error(body):
    """An error answer with the id that Tesla's support asks for."""
    txid, _seen.txid = getattr(_seen, "txid", None), None
    return {"x-txid": str(txid)[:80], "answer": body} if txid else body


def grants_specs(token):
    """Whether a token carries Vehicle Specs, or None when it doesn't say. Only for a hint, never to refuse a lookup."""
    try:
        part = str(token).split(".")[1]
        scopes = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("scp")
    except (IndexError, ValueError, AttributeError):
        return None
    scopes = scopes.split() if isinstance(scopes, str) else scopes
    return "vehicle_specs" in scopes if isinstance(scopes, list) else None


def _key_in(js):
    r = js.get("response") if isinstance(js, dict) else None
    return str(r.get("public_key") or "").lower() if isinstance(r, dict) else ""


class Tesla:
    def __init__(self, http=http):
        self.http, self.tokens, self.lock = http, {}, threading.Lock()

    def token(self, key, client_id, secret, fresh=False, note=lambda *a: None, scope=SPECS):
        with self.lock:
            tok = self.tokens.get(key)
            if tok and tok[1] > time.time() + 60 and not fresh:
                return tok[0]
        try:
            st, js = self.http("POST", AUTH_URL, form={"grant_type": "client_credentials", "client_id": client_id,
                                                       "client_secret": secret, "scope": scope, "audience": API_URL})
        except OSError as e:
            note("sign-in", None, f"No answer ({type(e).__name__})")
            raise TeslaError("refused", "Couldn't reach Tesla. Nothing was charged.")
        if st != 200 or not isinstance(js, dict) or not js.get("access_token"):
            note("sign-in", st, _error(js))
            if "scope" in str(js.get("error") if isinstance(js, dict) else "").lower():
                raise TeslaError("scope", f"Tesla hasn't given this app {NEEDS.get(scope, 'what it asked for')}. Nothing was charged.")
            if st in (400, 401, 403):
                raise TeslaError("key", f"Tesla didn't accept this account's key, or its app doesn't have {NEEDS.get(scope, 'what it asked for')}. Nothing was charged.")
            raise TeslaError("refused", f"Tesla's sign-in answered with error {st}. Nothing was charged.")
        try:
            life = float(js.get("expires_in") or 0)
        except (TypeError, ValueError):
            life = 0
        with self.lock:
            self.tokens[key] = (js["access_token"], time.time() + life)
        return js["access_token"]

    def sign_in(self, key, client_id, secret, note=lambda *a: None):
        """(token, whether it asked for Vehicle Specs and got a yes, a no or no word). Falls back to a plain sign-in, which tells a wrong key from a missing scope."""
        try:
            tok = self.token(key, client_id, secret, True, note)
            return tok, grants_specs(tok)
        except TeslaError as e:
            if e.kind not in ("key", "scope"):
                raise
        try:
            return self.token(key, client_id, secret, True, note, "openid"), False
        except TeslaError as e:
            raise TeslaError(e.kind, "Tesla didn't accept this client ID and secret. Nothing was charged." if e.kind in ("key", "scope") else str(e))

    def register(self, key, client_id, secret, domain, point, note=lambda *a: None):
        """Tesla's one-time registration of an app, free. Returns what to tell the person. `point` is our public key as Tesla writes it."""
        tok, _ = self.sign_in(key, client_id, secret, note)
        auth = {"Authorization": "Bearer " + tok}
        try:
            st, js = self.http("POST", API_URL + "/api/1/partner_accounts", headers=auth, js={"domain": domain})
        except OSError as e:
            note("register", None, f"No answer ({type(e).__name__})")
            raise TeslaError("refused", "Tesla didn't answer. Press it again in a minute.")
        finally:
            self.forget(key)      # the next lookup signs in again, now as a registered app
        note("register", st, js if st == 200 else _error(js))
        if st == 200:
            theirs = _key_in(js)
            if theirs and theirs != point:
                raise TeslaError("refused", f"Tesla registered the app, but read a different key at {domain}. Press it again in a few minutes.")
            return
        said = str((js.get("error") or js.get("message") or "") if isinstance(js, dict) else "").strip()
        low = said.lower()
        if "taken" in low:
            try:
                st, js = self.http("GET", f"{API_URL}/api/1/partner_accounts/public_key?{urllib.parse.urlencode({'domain': domain})}", headers=auth)
                note("register", st, js if st == 200 else _error(js))
            except OSError:
                st = None
            if st == 200 and _key_in(js) == point:
                raise TeslaError("taken", "Tesla already has this site's key for this address. If you registered this app before, it's done: try a lookup. If the key belongs to another app, give this one its own address.")
            raise TeslaError("refused", f"Tesla says this key or address already belongs to another app: {said[:200]}. Give this app its own address.")
        if "origin" in low or "root domain" in low:
            raise TeslaError("refused", f"Tesla wants https://{domain} as an Allowed Origin on this app at developer.tesla.com. Add it there, then press this again. Tesla said: {said[:200]}")
        raise TeslaError("refused", f"Tesla refused the registration (error {st})" + (f": {said[:300]}" if said else "."))

    def tokens_seen(self):
        with self.lock:
            return [t for t, _ in self.tokens.values()]

    def forget(self, key):
        with self.lock:
            self.tokens.pop(key, None)

    def options(self, key, client_id, secret, vin, note=lambda *a: None):
        """Tesla's other documented call about a car's options, asked once. Returns the status and body, whatever they are."""
        tok = self.token(key, client_id, secret, True, note, OPTIONS)
        try:
            st, js = self.http("GET", f"{API_URL}/api/1/dx/vehicles/options?vin={vin}", headers={"Authorization": "Bearer " + tok})
        except OSError as e:
            note("options", None, f"No answer ({type(e).__name__})")
            return None, None
        note("options", st, js if st == 200 else _error(js))
        return st, js

    def specs(self, key, client_id, secret, vin, note=lambda *a: None):
        """Tesla's record for the VIN. One call at most is ever charged. `note` gets each answer: step, status, body."""
        for attempt in (0, 1):
            tok = self.token(key, client_id, secret, fresh=attempt == 1, note=note)
            try:
                st, js = self.http("GET", f"{API_URL}/api/1/vehicles/{vin}/specs", headers={"Authorization": "Bearer " + tok})
            except OSError as e:
                note("lookup", None, f"No answer ({type(e).__name__})")
                raise TeslaError("unclear", "Tesla didn't answer in time. It may still have counted the lookup, so it's counted here.")
            note("lookup", st, js if st == 200 else _error(js))
            if st != 401:
                break
        if st == 200:
            rec = js.get("response", js) if isinstance(js, dict) else None
            if not isinstance(rec, dict) or not rec:
                raise TeslaError("unclear", "Tesla answered without a record. It may have counted the lookup, so it's counted here.")
            if rec.get("vin") and str(rec["vin"]).upper() != vin:
                raise TeslaError("unclear", "Tesla answered with a different car's record, so it wasn't saved. The lookup is counted.")
            return rec
        if st in (401, 403, 412):
            self.forget(key)  # a sign-in keeps the access it was given, so the next lookup asks for a new one
        if st == 404:
            raise TeslaError("none", "Tesla has no record for this VIN. Nothing was charged.")
        text = {401: "Tesla didn't accept this account's key.",
                402: "Tesla says this account needs billing set up, or has reached its limit.",
                403: "Tesla hasn't given this account's app Vehicle Specs, which lookups need.",
                412: "This account's Tesla app still needs Tesla's one-time registration. Press Register with Tesla under Accounts.",
                429: "Tesla says this account has reached a limit."}.get(st)
        if text:
            raise TeslaError("refused", text + " Nothing was charged.")
        if 300 <= st < 500:
            raise TeslaError("refused", f"Tesla refused the lookup (error {st}). Nothing was charged.")
        raise TeslaError("unclear", f"Tesla had a problem (error {st}). It may have counted the lookup, so it's counted here.")
