"""What the page and Claude can both do with the found cars. It never calls anything outside this server."""
import re
from datetime import datetime

import match as M
import vin as V
from store import Problem, whole


class Service:
    def __init__(self, store):
        self.store = store

    def save_found(self, item, by):
        """Accepts a plain entry, or a listing as the VIN collector writes it. Returns what the store says, with any problem with the VIN."""
        if not isinstance(item, dict):
            raise Problem("Each car has to be an object.")
        empty = [k for k in FIELDS if k in item and item[k] in (None, "", [])]  # taken back, or never known
        item = {**item, "link": item.get("link") or item.get("url"), "paint": item.get("paint") or item.get("exterior"),
                "note": item.get("note") or item.get("listing_text"),
                "location": item.get("location") or ", ".join(str(item[k]) for k in ("city", "state") if item.get(k))}
        if isinstance(item.get("accidents"), bool):
            item["accidents"] = "Reported" if item["accidents"] else "None"
        vin, ad, cid = read_vin(item.get("vin")), read_ad(item), item.get("id")
        if cid is not None and (isinstance(cid, bool) or not isinstance(cid, int)):
            raise Problem("id has to be a car's number from list_found_cars.")
        if not vin and not ad["link"] and not cid:
            raise Problem("A car needs a VIN, or the ad's link when the ad doesn't show one.")
        if ad["not_a_match"] and not ad["why"]:
            raise Problem("Say why it's not a match.")
        clear = [k for k in empty if (vin if k == "vin" else ad[k]) is None]
        return {**self.store.save_found(vin, ad, by, cid, clear), "problem": vin_problem(vin)}

    def check(self, item):
        """Is this ad's car on the list? A short answer, from a VIN, a link or the few details a search result shows."""
        if not isinstance(item, dict):
            raise Problem("Each car has to be an object.")
        state, how, ids = self.store.check(read_vin(item.get("vin")), read_ad(item))
        cars = [self.store.found(cid=i)[0] for i in ids]
        brief = lambda c: {"id": c["id"], "vin": c["vin"], "price": c["ad"].get("price"), "seen": c["ad"].get("seen"), "status": c["ad"].get("status"), "checked": c["ad"].get("checked"), "screen_checked": c["ad"].get("screen_checked"), "call": c["ad"].get("call"), "answer": c["answer"]}
        return {"is": state, "known_by": how, "cars": [{k: v for k, v in brief(c).items() if v is not None} for c in cars]}

    def edit(self, cid, form):
        """A car's facts as typed on the page. Only what's in the form changes, and empty means unknown. Returns (id, what to tell the person)."""
        yesno = {"yes": True, "no": False, "": None}
        asked = {k: str(v).strip() for k, v in form.items() if k in FIELDS}
        item = {k: v or None for k, v in asked.items()}
        for k in asked:
            if k in BOOLS:
                if asked[k] not in yesno:
                    raise Problem("Pick yes, no or unknown.")
                item[k] = yesno[asked[k]]
        ad = read_ad(item)
        new = {k: read_vin(item[k]) if k == "vin" else ad[k] for k in asked}
        if not new:
            return cid, "Nothing was changed."
        cid, joined = self.store.edit(cid, new)
        bad = "vin" in new and vin_problem(new["vin"])
        return cid, "Saved. Claude leaves what you set alone." + (" That VIN was already on the list, so the two are one car now." if joined else "") + (f" But check the VIN: {bad}" if bad else "")

    def found(self, **which):
        """Cars as the page and Claude see them, best first. The ones the person isn't interested in come last."""
        want = self.store.want()
        cars = sorted((found_view(f, want) for f in self.store.found(**which)), key=lambda c: (c["match"]["order"], c["ad"].get("price") or 10**9))
        names = {c["id"]: c for c in cars}
        for c in cars:
            c["maybe"] = [{"id": o["id"], "vin": o["vin"], "title": o["title"], "ad": o["ad"]} for o in (names.get(i) or found_view(self.store.found(cid=i)[0], want) for i in c["maybe"])]
        return cars


BOOLS = ("free_supercharging", "fsd", "premium_connectivity", "screen_checked", "not_a_match")
CALLS = ("look it up", "skip it")
STATUS = ("for sale", "sold", "gone")
REASONS = ("price", "color", "miles", "options", "location", "condition")


def read_vin(text):
    vin = re.sub(r"[^A-Z0-9]", "", V.clean(text))
    if vin and not 5 <= len(vin) <= 24:
        raise Problem("A VIN has 17 letters and numbers.")
    return vin or None


def read_ad(item):
    """Every fact about a car, checked and in one spelling, None where nothing was given."""
    ad = {k: _text(item.get(k), n) for k, n in TEXTS.items()}
    if ad["link"] and not re.match(r"https?://[A-Za-z0-9]", ad["link"]):
        raise Problem("The ad link has to start with http:// or https://.")
    model = re.fullmatch(r"(?:tesla\s+)?(?:model\s*)?([SX3Y])", ad["model"] or "", re.I)
    if model:
        ad["model"] = "Model " + model[1].upper()
    for k in ("found", "seen"):
        if ad[k]:
            try:
                ad[k] = datetime.strptime(ad[k], "%Y-%m-%d").strftime("%Y-%m-%d")
            except ValueError:
                raise Problem("Dates have to look like 2026-12-29.")
    for k in BOOLS:
        ad[k] = item.get(k)
        if ad[k] is not None and not isinstance(ad[k], bool):
            raise Problem(f"{k} has to be true or false, or left out when the ad doesn't say.")
    ad["price"], ad["miles"], ad["year"] = whole(item.get("price"), 10_000_000), whole(item.get("miles"), 2_000_000), whole(item.get("year"), 2100) or None
    call = str(item.get("call") or "").strip().lower()
    if call and call not in CALLS:
        raise Problem('call has to be "look it up" or "skip it".')
    ad["call"] = call or None
    ad["status"] = str(item.get("status") or "").strip().lower().replace("\u2019", "'") or None
    if ad["status"] not in (None, *STATUS, "couldn't check"):
        raise Problem('status has to be "for sale", "sold", "gone" or "couldn\'t check".')
    return ad


TEXTS = {"vin_from": 40, "model": 30, "trim": 40, "paint": 60, "interior": 60, "options": 600, "autopilot": 80, "computer": 40, "mcu": 40, "title_status": 60, "accidents": 120, "seller": 80,
         "location": 120, "marketplace": 40, "seen_on": 40, "link": 600, "found": 10, "seen": 10, "note": 800, "why": 500}


def _text(v, n):
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    if v is None or isinstance(v, (dict, bool)):
        return None
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(v))).strip()[:n] or None


FIELDS = ("vin", "year", "price", "miles", "call", "status", *BOOLS, *TEXTS)


def vin_problem(vin):
    if not vin:
        return None
    try:
        V.decode(vin)
    except V.BadVin as e:
        return str(e)


def found_view(f, want):
    ad, bad = f["ad"], vin_problem(f["vin"])
    d = {} if bad or not f["vin"] else V.decode(f["vin"])
    title = " ".join(str(x) for x in (ad.get("year") or d.get("year"), ad.get("model") or d.get("model"), ad.get("trim")) if x) or "Unknown car"
    m, far = M.match(want, ad, f["vin"]), M.distance(want.get("home"), ad.get("location"))
    if ad.get("not_a_match"):
        m = {**m, "level": "no", "headline": "Not a match", "order": m["order"] + 10**6}
    elif ad.get("call") == "skip it":  # below the ones worth a look that fit as well
        m = {**m, "order": m["order"] + 5000}
    if ad.get("status") in ("sold", "gone"):
        m = {**m, "order": m["order"] + 5 * 10**6}
    if f["answer"] == "no":
        m = {**m, "order": m["order"] + 10**7}
    return {**f, "title": title, "vin_problem": bad, "miles_away": far if far is not None else M.rough_distance(want.get("home"), ad.get("location")), "miles_rough": far is None, "home": want.get("home"), "match": m}
