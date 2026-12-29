"""What the page and Claude can both do. Every rule about money and ownership is enforced here."""
import re
import sqlite3
import threading
from datetime import datetime

import codes as C
import match as M
import nhtsa
import raw
import report as R
import vin as V
from store import Problem, point
from tesla import Tesla, TeslaError, http

DAY = 86400
KEY_PATH = "/.well-known/appspecific/com.tesla.3p.public-key.pem"     # where Tesla looks for an app's public key
DOMAIN = re.compile(r"(?=.{4,200}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,40}")


class Service:
    def __init__(self, store, get=http):
        self.store, self.get, self.tesla = store, get, Tesla(get)
        self._guard, self._busy = threading.Lock(), {}

    # -- cars
    def _lock_for(self, vin):
        with self._guard:
            return self._busy.setdefault(vin, threading.Lock())

    @staticmethod
    def free_vin(text):
        return V.decode(text)["vin"]

    def saved(self, vin):
        car = self.store.car(vin)
        return car and {**R.report(vin, car["record"]), "looked_up": car["at"], "by": car["by"]}

    def lookup(self, person, vin, account_id=None, fresh=False):
        """(report, charged). A saved car is returned free. Otherwise one of this person's own accounts pays."""
        vin = V.decode(vin)["vin"]
        before = self.store.car(vin)
        if before and not fresh:
            return self.saved(vin), False
        mine = self.store.accounts(person)
        if not mine:
            raise Problem("Add your own Tesla app on the Accounts page first.")
        if not account_id:
            raise Problem("Pick which of your accounts pays for this lookup.")
        with self._lock_for(vin):
            now = self.store.car(vin)
            if now and (not fresh or not before or now["at"] > before["at"]):  # someone else just looked it up
                return self.saved(vin), False
            client_id, secret = self.store.keys(person, account_id)
            name = next(a["name"] for a in mine if a["id"] == account_id)
            row = self.store.reserve(person, account_id, vin)
            got = []
            try:
                rec = self.tesla.specs(account_id, client_id, secret, vin, lambda *a: got.append(a))
            except TeslaError as e:
                if e.kind != "unclear":
                    self.store.refund(row)
                self._keep(person, name, vin, got, (client_id, secret), str(e))
                raise Problem(str(e))
            self.store.save_car(vin, R.tidy(rec), person, name)
            self._keep(person, name, vin, got, (client_id, secret), "Saved.")
            return self.saved(vin), True

    def try_options(self, person, vin, account_id):
        """A test of Tesla's options call on one car. Tesla gives it no price, so it counts as much as a lookup, refused or not. Nothing is saved as the car's record."""
        vin = V.decode(vin)["vin"]
        client_id, secret = self.store.keys(person, account_id)
        name = next(a["name"] for a in self.store.accounts(person) if a["id"] == account_id)
        row, got, st = self.store.reserve(person, account_id, vin), [], 0
        key = account_id + "/options"  # a sign-in of its own, so it never mixes with the one for lookups
        try:
            st, js = self.tesla.options(key, client_id, secret, vin, lambda *a: got.append(a))
        except TeslaError as e:
            said = str(e)
        else:
            said = options_said(st, js)
        if st == 0 or st and st >= 500:  # Tesla doesn't bill a sign-in or its own failures
            self.store.refund(row)
        else:
            said += " Counted as $0.10."
        self._keep(person, name, vin, got, (client_id, secret), said)
        self.tesla.forget(key)
        return said, st == 200

    def _keep(self, person, account, vin, got, secrets, said):
        """Tesla's answers, cleaned and kept for debugging. A problem here never costs anyone a lookup."""
        try:
            token = self.tesla.tokens_seen()
            rows = [(step, status, raw.pack(raw.clean(body, (*secrets, *token)))) for step, status, body in got]
            if said == "Saved." and rows:
                self.store.save_raw(vin, rows[-1][2])
            self.store.save_answers(person, account, vin, rows, said)
        except (sqlite3.Error, ValueError, TypeError, RecursionError) as e:
            print(f"Tesla's answer couldn't be kept: {type(e).__name__}", flush=True)

    def raw(self, vin):
        """Tesla's saved answer for a car, with what this site doesn't recognize in it. Free."""
        car = self.store.car(vin)
        if not car:
            raise Problem("This car hasn't been looked up yet, so there's no answer to show.")
        kept = self.store.raw(vin)
        body = kept[0]["body"] if kept else car["record"]
        return {"vin": vin, "at": kept[0]["at"] if kept else car["at"], "whole": bool(kept), "body": body, "unknown": raw.unknown(body)}

    def unknowns(self):
        """Everything this site didn't recognize, over all saved answers."""
        codes, fields = {}, {}
        for r in self.store.raw():
            u = raw.unknown(r["body"])
            for c in u["codes"]:
                k = codes.setdefault(c["code"], {"code": c["code"], "name": c["name"], "cars": 0})
                k["cars"], k["name"] = k["cars"] + 1, k["name"] or c["name"]
            for f in u["fields"]:
                fields[f] = fields.get(f, 0) + 1
        return {"codes": sorted(codes.values(), key=lambda c: -c["cars"]), "fields": [{"field": f, "cars": n} for f, n in sorted(fields.items(), key=lambda x: -x[1])]}

    def cars(self):
        return [{**R.short(c["vin"], c["record"]), "looked_up": c["at"], "by": c["by"]} for c in self.store.cars()]

    def free_facts(self, vin):
        """Public federal data and what the VIN says, for any car, at no cost."""
        d = V.decode(vin)
        return {"decoded": d,
                "build": self.store.fact("vpic:" + d["vin"], 365 * DAY, lambda: nhtsa.build_record(d["vin"], d["year"], self.get)),
                "recalls": self.store.fact(f"recalls:{d['model']}:{d['year']}", 7 * DAY, lambda: nhtsa.recalls(d["model"], d["year"], self.get))
                if d["year"] else None}

    # -- accounts
    def add_account(self, person, name, client_id, secret):
        client_id, secret = client_id.strip(), secret.strip()
        if not (8 <= len(client_id) <= 200 and 8 <= len(secret) <= 400) or re.search(r"\s", client_id + secret):
            raise Problem("Paste the client ID and the client secret from your own Tesla app.")
        got = []
        try:
            _, specs = self.tesla.sign_in("new", client_id, secret, lambda *a: got.append(a))  # a sign-in only, which Tesla doesn't charge for
        except TeslaError as e:
            self._keep(person, name.strip()[:40], None, got, (client_id, secret), str(e))
            raise Problem(str(e) + " The account wasn't added.")
        finally:
            self.tesla.forget("new")
        self.store.add_account(person, name.strip(), client_id, secret)
        return "Tesla accepted the key, and the account is added." if specs is not False else \
            "The account is added, but Tesla hasn't given its app Vehicle Specs, so lookups won't work."

    def register(self, person, account_id, address):
        """Everything Tesla's one-time registration needs, from one button. Safe to press again."""
        domain = re.sub(r"^https?://", "", str(address or "").strip().lower()).split("/")[0].rstrip(".")
        if not DOMAIN.fullmatch(domain):
            raise Problem("Type the web address this page opens at, like finder.example.com.")
        client_id, secret = self.store.keys(person, account_id)
        name = next(a["name"] for a in self.store.accounts(person) if a["id"] == account_id)
        pem = self.store.tesla_key(domain, make=True)
        self._reachable(domain, pem)
        got, said = [], "Registered."
        try:
            self.tesla.register(account_id, client_id, secret, domain, point(pem), lambda *a: got.append(a))
        except TeslaError as e:
            said = str(e)
            raise Problem(said)
        finally:
            self._keep(person, name, None, got, (client_id, secret), said)
        self.store.registered(person, account_id, domain)
        return f"Done. Tesla registered {name} for {domain}. Keep the Pangolin rule in place, because Tesla wants the key to stay readable."

    def _reachable(self, domain, pem):
        """Read the key the way Tesla will. When this server can't reach its own address at all, Tesla still gets to try."""
        try:
            st, body = self.get("GET", f"https://{domain}{KEY_PATH}", timeout=10)
        except (OSError, ValueError):
            return
        if st == 200 and isinstance(body, str) and "".join(body.split()) == "".join(pem.split()):
            return
        if st in (301, 302, 303, 307, 308, 401, 403) or st == 200:
            raise Problem(f"The key is ready, but https://{domain} still asks for a login before showing it. Add the Pangolin rule from step 2, then press this again.")
        raise Problem(f"The key is ready, but https://{domain} answered with error {st} instead of showing it. Check that this address opens this site, then press this again.")

    def remove_account(self, person, account_id):
        self.store.remove_account(person, account_id)
        self.tesla.forget(account_id)

    # -- cars found in ads
    def save_found(self, item, by):
        """Accepts a plain entry, or a listing as the VIN collector writes it. Returns (vin, added or updated, vin problem)."""
        if not isinstance(item, dict):
            raise Problem("Each car has to be an object with a vin.")
        vin = re.sub(r"[^A-Z0-9]", "", V.clean(item.get("vin")))
        if not 5 <= len(vin) <= 24:
            raise Problem("A car needs a VIN.")
        item = {**item, "link": item.get("link") or item.get("url"), "paint": item.get("paint") or item.get("exterior"),
                "note": item.get("note") or item.get("listing_text"),
                "location": item.get("location") or ", ".join(str(item[k]) for k in ("city", "state") if item.get(k))}
        if isinstance(item.get("accidents"), bool):
            item["accidents"] = "Reported" if item["accidents"] else "None"
        ad = {k: _text(item.get(k), n) for k, n in TEXTS.items()}
        if ad["link"] and not re.match(r"https?://[A-Za-z0-9]", ad["link"]):
            raise Problem("The ad link has to start with http:// or https://.")
        for k in ("found", "seen"):
            if ad[k]:
                try:
                    ad[k] = datetime.strptime(ad[k], "%Y-%m-%d").strftime("%Y-%m-%d")
                except ValueError:
                    raise Problem("Dates have to look like 2026-12-29.")
        for k in ("free_supercharging", "fsd", "premium_connectivity", "dismissed"):
            ad[k] = item.get(k)
            if ad[k] is not None and not isinstance(ad[k], bool):
                raise Problem(f"{k} has to be true or false, or left out when the ad doesn't say.")
        ad["price"], ad["miles"] = _whole(item.get("price"), 10_000_000), _whole(item.get("miles"), 2_000_000)
        year = _whole(item.get("year"), 2100)
        ad["year"] = year or None
        call = str(item.get("call") or "").strip().lower()
        if call and call not in ("look it up", "skip it"):
            raise Problem('call has to be "look it up" or "skip it".')
        ad["call"] = call or None
        gone, out = ad.pop("dismissed"), item.get("not_a_match")
        if out is not None and not isinstance(out, bool):
            raise Problem("not_a_match has to be true or false.")
        if out and not ad["why"]:
            raise Problem("Say why it's not a match.")
        ad["not_a_match"] = out
        return vin, self.store.save_found(vin, ad, by, gone), vin_problem(vin)

    def found(self, vin=None, dismissed=False, person=None):
        records = {c["vin"]: c for c in self.store.cars()}
        want = self.store.want(person)
        return sorted((found_view(f, records.get(f["vin"]), want) for f in self.store.found(vin, dismissed)),
                      key=lambda c: (c["match"]["order"], c["ad"].get("price") or 10**9))

    def check_out(self, vin, rep, person=None):
        """A saved car against this person's want list, with its ad when there is one."""
        f = self.store.found(vin)
        return M.match(self.store.want(person), f[0]["ad"] if f else {}, vin, rep)


TEXTS = {"vin_from": 40, "model": 30, "trim": 40, "paint": 60, "interior": 60, "options": 600, "autopilot": 80, "computer": 40, "mcu": 40, "title_status": 60, "accidents": 120, "seller": 80,
         "location": 120, "marketplace": 40, "link": 600, "found": 10, "seen": 10, "note": 800, "why": 500}


def option_codes(js):
    """The codes in an options answer, wherever the list sits. A code marked inactive isn't counted."""
    js = js.get("response", js) if isinstance(js, dict) else js
    for v in [js, *(js.values() if isinstance(js, dict) else [])]:
        if isinstance(v, list):
            return [C.norm(i.get("code") if isinstance(i, dict) else i) for i in v if not isinstance(i, dict) or i.get("code") and i.get("isActive") is not False]
    return []


def options_said(st, js):
    if st is None:
        return "Tesla didn't answer in time."
    if st == 200:
        codes = [c for c in option_codes(js) if c]
        if not codes:
            return "Tesla answered, but gave no option codes."
        sc = next((c for c in codes if re.fullmatch(r"SC0\d", c)), None)
        return f"It works for this car: Tesla gave {len(codes)} option codes, " + (f"and {sc} is the Supercharging one." if sc else "but none is about Supercharging.")
    if st in (401, 403):
        return f"Tesla refused (error {st}). This app's access doesn't cover this call for this car."
    if st == 404:
        return "Tesla has nothing to show for this car on this call (error 404)."
    return f"Tesla had a problem (error {st})." if st >= 500 else f"Tesla refused (error {st})."


def _text(v, n):
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    if v is None or isinstance(v, (dict, bool)):
        return None
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(v))).strip()[:n] or None


def vin_problem(vin):
    try:
        V.decode(vin)
    except V.BadVin as e:
        return str(e)


def found_view(f, car, want):
    ad, bad = f["ad"], vin_problem(f["vin"])
    d = {} if bad else V.decode(f["vin"])
    title = " ".join(str(x) for x in (ad.get("year") or d.get("year"), ad.get("model") or d.get("model"), ad.get("trim")) if x) or "Unknown car"
    rep = R.report(f["vin"], car["record"]) if car else None
    m = M.match(want, ad, f["vin"], rep)
    if ad.get("not_a_match"):
        m = {**m, "level": "no", "headline": "Not a match", "order": m["order"] + 10**6}
    return {**f, "title": title, "vin_problem": bad, "looked_up": car["at"] if car else None, "notes": compare(ad, rep) if rep else [],
            "miles_away": M.distance(want.get("home"), ad.get("location")), "home": want.get("home"),
            "match": m, "result": R.short(f["vin"], car["record"]) if car else None}


def compare(ad, rep):
    """What Tesla's record adds to the ad, and where the two disagree. Finds come first."""
    v = {x["key"]: x for x in rep["verdicts"]}
    facts = dict(map(tuple, rep["facts"]))
    finds, off = [], []
    for key, claim, what in (("supercharging", "free_supercharging", "Free Supercharging that transfers"), ("fsd", "fsd", "Bought Full Self-Driving"),
                             ("connectivity", "premium_connectivity", "Premium Connectivity")):
        said, rec = ad.get(claim), v[key]
        if rec["status"] == "yes" and said is not True:
            finds.append({"kind": "find", "key": key, "text": f"{what} is on Tesla's record, and the ad " + ("says it isn't." if said is False else "doesn't mention it.")})
        elif rec["status"] == "no" and said is True:
            off.append({"kind": "differs", "key": key, "text": f"The ad claims {what if key == 'connectivity' else what[0].lower() + what[1:]}. Tesla's record says: {rec['answer']}."})
    for label, a, b, x, y in (("trim", M.trim(ad.get("trim")), M.trim(facts.get("Trim")), ad.get("trim"), facts.get("Trim")),
                              ("paint", M.shade(ad.get("paint")), M.shade(facts.get("Paint")), ad.get("paint"), facts.get("Paint")),
                              ("interior", M.shade(ad.get("interior"), True), M.shade(facts.get("Interior"), True), ad.get("interior"), facts.get("Interior")),
                              ("Autopilot computer", M.computer(ad.get("computer")), M.computer(v["computer"]["answer"]) if v["computer"]["status"] == "info" else None, ad.get("computer"), v["computer"]["answer"]),
                              ("year", ad.get("year") and str(ad["year"]), rep["year"] and str(rep["year"]), ad.get("year"), rep["year"])):
        if a and b and a != b:
            off.append({"kind": "differs", "key": label, "text": f"The ad gives the {label} as {x}. Tesla's record says {y}."})
    return finds + off


def _whole(v, top):
    if v in (None, "") or isinstance(v, bool):
        return None
    m = re.fullmatch(r"\$?\s*([\d,]+(?:\.\d+)?)\s*(k)?\s*(?:mi|miles)?\.?", str(v).strip().lower())
    if not m:
        raise Problem("Year, price and miles have to be numbers.")
    n = round(float(m[1].replace(",", "") or 0) * (1000 if m[2] else 1))
    if not 0 <= n <= top:
        raise Problem("Year, price or miles is out of range.")
    return n
