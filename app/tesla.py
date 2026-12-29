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
    """kind: refused (nothing charged), none (no record, nothing charged), unclear (may have been charged)."""
    def __init__(self, kind, text):
        super().__init__(text)
        self.kind = kind


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


ASK = "If Vehicle Specs isn't listed on the app's API and Scopes page, ask Tesla for it through Support Inquiry in its developer dashboard."
_seen = threading.local()
_opener = urllib.request.build_opener(_NoRedirect)


def http(method, url, headers=None, form=None, timeout=30):
    """(status, parsed body, or plain text when it isn't JSON). Raises OSError when there was no answer. Never follows a redirect."""
    data = urllib.parse.urlencode(form).encode() if form is not None else None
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


class Tesla:
    def __init__(self, http=http):
        self.http, self.tokens, self.lock = http, {}, threading.Lock()

    def token(self, key, client_id, secret, fresh=False, note=lambda *a: None):
        with self.lock:
            tok = self.tokens.get(key)
            if tok and tok[1] > time.time() + 60 and not fresh:
                return tok[0]
        try:
            st, js = self.http("POST", AUTH_URL, form={"grant_type": "client_credentials", "client_id": client_id,
                                                       "client_secret": secret, "scope": "openid vehicle_specs", "audience": API_URL})
        except OSError as e:
            note("sign-in", None, f"No answer ({type(e).__name__})")
            raise TeslaError("refused", "Couldn't reach Tesla. Nothing was charged.")
        if st != 200 or not isinstance(js, dict) or not js.get("access_token"):
            note("sign-in", st, _error(js))
            if "scope" in str(js.get("error") if isinstance(js, dict) else "").lower():
                raise TeslaError("refused", f"Tesla hasn't given this app Vehicle Specs. {ASK} Nothing was charged.")
            if st in (400, 401, 403):
                raise TeslaError("refused", f"Tesla didn't accept this account's key, or its app doesn't have Vehicle Specs yet. {ASK} Nothing was charged.")
            raise TeslaError("refused", f"Tesla's sign-in answered with error {st}. Nothing was charged.")
        try:
            life = float(js.get("expires_in") or 0)
        except (TypeError, ValueError):
            life = 0
        with self.lock:
            self.tokens[key] = (js["access_token"], time.time() + life)
        return js["access_token"]

    def tokens_seen(self):
        with self.lock:
            return [t for t, _ in self.tokens.values()]

    def forget(self, key):
        with self.lock:
            self.tokens.pop(key, None)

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
        if st == 404:
            raise TeslaError("none", "Tesla has no record for this VIN. Nothing was charged.")
        text = {401: "Tesla didn't accept this account's key.",
                402: "Tesla says this account needs billing set up, or has reached its limit.",
                403: f"This account's Tesla app doesn't have Vehicle Specs. {ASK}",
                412: "This account's Tesla app still needs Tesla's one-time registration.",
                429: "Tesla says this account has reached a limit."}.get(st)
        if text:
            raise TeslaError("refused", text + " Nothing was charged.")
        if 300 <= st < 500:
            raise TeslaError("refused", f"Tesla refused the lookup (error {st}). Nothing was charged.")
        raise TeslaError("unclear", f"Tesla had a problem (error {st}). It may have counted the lookup, so it's counted here.")
