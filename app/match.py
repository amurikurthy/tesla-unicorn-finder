"""How a car measures up against one person's want list. Tesla's record wins over the ad; unknown stays unknown."""
import csv
import math
import os
import re
from datetime import date

import vin as V

_SHADES = [("gray", r"midnight silver|gr[ae]y|steel|dolphin|graphite|charcoal"), ("silver", r"san simeon|quicksilver|light silver|titanium"),
           ("blue", r"blue"), ("black", r"black|ebony"), ("white", r"white"), ("red", r"red|maroon|burgundy"), ("brown", r"brown"), ("green", r"green")]
_SEATS = [("black", r"black|ebony"), ("white", r"white"), ("tan", r"tan|beige|cream|brown"), ("gray", r"gr[ae]y")]


def shade(text, seats=False):
    """A color family, or None when the words don't settle it. Plain "silver" could be Midnight Silver, so it doesn't."""
    low = re.sub(r"(light|gray|grey|black|white|dark)\s+headliner", "", str(text or "").lower())
    hits = [n for n, rx in (_SEATS if seats else _SHADES) if re.search(rf"\b(?:{rx})\b", low)]
    if "gray" in hits and "silver" in hits:
        hits = ["silver"] if "light" in low else ["gray"]
    return hits[0] if len(hits) == 1 else None


def trim(text):
    m = re.search(r"(?<![A-Z0-9])(P?(?:40|60|70|75|85|90|100)D?)(?![A-Z0-9])", re.sub(r"\bP\s+(?=\d)", "P", str(text or "").upper()))
    return m[1] if m else None


def computer(text):
    m = re.search(r"(?<![\d.])([1-4])(\.[05])?(?![\d.])", str(text or ""))
    return m and m[1] + (".5" if m[2] == ".5" else "")


# -- distance, worked out here from a built-in town list
_towns = {}


def _town(text):
    if not _towns:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "towns.tsv"), encoding="utf-8") as f:
            for name, st, lat, lon in csv.reader(f, delimiter="\t"):
                _towns[_key(name), st] = (float(lat), float(lon))
    m = re.match(r"\s*([^,]+),\s*([A-Za-z]{2}|[A-Za-z ]{4,20})\b", str(text or ""))
    if not m:
        return None
    st = m[2].strip().upper()
    return _towns.get((_key(m[1]), _STATES.get(st, st)))


def known_town(text):
    return _town(text) is not None


def state(text):
    """The two letters for a state's name or letters, or None."""
    st = str(text or "").strip().upper()
    return _STATES.get(st, st if st in _STATES.values() else None)


def _key(name):
    return re.sub(r"[^a-z]", "", re.sub(r"\bst\.?\s", "saint ", name.lower() + " "))


_STATES = {n.upper(): a for a, n in (x.split(":") for x in (
    "AL:Alabama AK:Alaska AZ:Arizona AR:Arkansas CA:California CO:Colorado CT:Connecticut DE:Delaware DC:District_of_Columbia FL:Florida GA:Georgia HI:Hawaii "
    "ID:Idaho IL:Illinois IN:Indiana IA:Iowa KS:Kansas KY:Kentucky LA:Louisiana ME:Maine MD:Maryland MA:Massachusetts MI:Michigan MN:Minnesota MS:Mississippi "
    "MO:Missouri MT:Montana NE:Nebraska NV:Nevada NH:New_Hampshire NJ:New_Jersey NM:New_Mexico NY:New_York NC:North_Carolina ND:North_Dakota OH:Ohio OK:Oklahoma "
    "OR:Oregon PA:Pennsylvania RI:Rhode_Island SC:South_Carolina SD:South_Dakota TN:Tennessee TX:Texas UT:Utah VT:Vermont VA:Virginia WA:Washington "
    "WV:West_Virginia WI:Wisconsin WY:Wyoming").replace("_", "\u00a0").split(" "))}
_STATES = {k.replace("\u00a0", " "): v for k, v in _STATES.items()}


def state_of(text):
    m = re.search(r",\s*([A-Za-z]{2}|[A-Za-z ]{4,20})\s*(?:\d{5})?\s*$", str(text or ""))
    st = m and m[1].strip().upper()
    return _STATES.get(st, st if st in _STATES.values() else None) if st else None


def distance(home, place):
    a, b = _town(home), _town(place)
    if not a or not b:
        return None
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return round(3959 * 2 * math.asin(math.sqrt(h)))


# -- the match
def match(want, ad, vin, rep):
    """{checks, call, ...}. States: yes, claimed (only the ad says so), maybe, unknown, no."""
    try:
        d = V.decode(vin)
    except V.BadVin:
        d = {}
    v = {x["key"]: x for x in rep["verdicts"]} if rep else {}
    facts = dict(map(tuple, rep["facts"])) if rep else {}
    out = []

    def add(key, label, state, text, must=False):
        out.append({"key": key, "label": label, "state": state, "text": text, "must": must})

    def perk(key, label, claim):
        said, rec = ad.get(claim), v.get(key, {}).get("status")
        if rec == "yes":
            add(key, label, "yes", "On Tesla's record", True)
        elif rec == "no":
            add(key, label, "no", "Tesla's record: " + v[key]["answer"][0].lower() + v[key]["answer"][1:], True)
        elif said is True:
            add(key, label, "claimed", "The ad says so" + (", and Tesla's record doesn't settle it" if rep else ", so Tesla's record has to confirm it"), True)
        elif said is False:
            add(key, label, "no", "The ad says no", True)
        else:
            add(key, label, "unknown", "Tesla's record doesn't settle it" if rep else "Only Tesla's record can settle it", True)

    if want.get("free_supercharging"):
        perk("supercharging", "Free Supercharging", "free_supercharging")
        if d and v.get("supercharging", {}).get("status") != "yes":
            state, why = V.could_have_sc01(d, _day(facts.get("Built")), trim(facts.get("Trim")) or trim(ad.get("trim")))
            add("could", "Build date", state, why, True)
    if want.get("fsd_bought"):
        if d and v.get("fsd", {}).get("status") != "yes" and V.too_old_for_fsd(d, _day(facts.get("Built"))):
            add("fsd", "FSD, bought", "no", "Built before the Autopilot computer that FSD needs" + (", though the ad claims it" if ad.get("fsd") else ""), True)
        else:
            perk("fsd", "FSD, bought", "fsd")
    if want.get("premium_connectivity"):
        perk("connectivity", "Premium Connectivity", "premium_connectivity")
    if want.get("computers"):
        rec, said = computer(v.get("computer", {}).get("answer")) if v.get("computer", {}).get("status") == "info" else None, computer(ad.get("computer"))
        got = rec or said
        if not got:
            add("computer", "Autopilot computer", "unknown", "Neither the ad nor the VIN says" if not rep else "Not in Tesla's record", True)
        else:
            ok = got in [computer(x) for x in want["computers"]] or float(got) > max(float(computer(x)) for x in want["computers"])
            add("computer", "Autopilot computer", "yes" if ok else "no", f"Hardware {got}" + ("" if rec else ", the ad says"), True)
    mcu = {"VC01": "3", "VC00": "2"}.get(next((i["code"] for g in rep["equipment"] for i in g["items"] if i["code"] in ("VC00", "VC01")), "")) if rep else None
    mcu, said = mcu or computer(ad.get("mcu")), not mcu
    if mcu:
        add("mcu", "Touchscreen", "maybe" if mcu == "1" else "yes", f"MCU{mcu}" + (", a swap you can do" if mcu == "1" else "") + (", the ad says" if said else ""))
    model, year = d.get("model") or ad.get("model"), (rep or {}).get("year") or d.get("year") or ad.get("year")
    if want.get("models"):
        add("model", "Model", "unknown" if not model else "yes" if model in want["models"] else "no", str(model or "Unknown"), True)
    if want.get("years"):
        add("year", "Year", "unknown" if not year else "yes" if str(year) in map(str, want["years"]) else "no", str(year or "Unknown"), True)
    t = trim(facts.get("Trim")) or trim(ad.get("trim"))
    if t and t.startswith("P") and want.get("performance_cars") is False:
        add("trim", "Trim", "no", f"{t}, a performance car", True)
    elif want.get("trims"):  # a P90D counts as a 90D for someone who takes performance cars
        add("trim", "Trim", "unknown" if not t else "yes" if t in want["trims"] or t.lstrip("P") in want["trims"] else "no", t or str(facts.get("Trim") or ad.get("trim") or "Not stated"))
    price, miles = ad.get("price"), ad.get("miles")
    if want.get("price"):
        top = want.get("price_top_car") or 0
        if price is None:
            add("price", "Price", "unknown", "Not stated")
        elif price < want["price"]:
            add("price", "Price", "yes", f"${price:,}, under ${want['price']:,}")
        elif price <= top and t in (want.get("top_car_trims") or []) and miles is not None and miles <= (want.get("top_car_miles") or 0):
            add("price", "Price", "yes", f"${price:,}, allowed for a low-mileage {t}")
        elif price <= top and (miles is None or not t):
            add("price", "Price", "maybe", f"${price:,}, only for a low-mileage top trim")
        else:
            add("price", "Price", "no", f"${price:,}, over your limit")
    if want.get("paint") or want.get("paint_maybe"):
        raw = facts.get("Paint") or ad.get("paint")
        s = shade(raw)
        add("paint", "Paint", "unknown" if not s else "yes" if s in (want.get("paint") or []) else "maybe" if s in (want.get("paint_maybe") or []) else "no",
            (str(raw) if raw else "Not stated") + (", at the right price" if s in (want.get("paint_maybe") or []) and s not in (want.get("paint") or []) else ""))
    if want.get("seats"):
        raw = next((x for x in (facts.get("Interior"), facts.get("Seats"), ad.get("interior")) if shade(x, True)), None) or ad.get("interior")
        s = shade(raw, True)
        add("seats", "Seats", "unknown" if not s else "yes" if s in want["seats"] else "no", str(raw or "Not stated"))
    if want.get("states_out") and state_of(ad.get("location")) in want["states_out"]:
        add("place", "Location", "no", f"In {state_of(ad['location'])}, a state you leave out")

    if ad:
        said = str(ad.get("title_status") or "")
        clean = re.search(r"\bclean\b", said, re.I) and not re.search(r"\bnot\b|rebuilt|salvage", said, re.I)
        add("title", "Title", "unknown" if not said else "yes" if clean else "no", said or "Not stated")
        said = str(ad.get("accidents") or "")
        none = re.fullmatch(r"(?:0|none|no|zero|false)(?:\s+\w+){0,4}\.?", said.strip(), re.I)
        add("accidents", "Accidents", "unknown" if not said else "yes" if none else "no", said or "Not stated")

    n = {k: sum(c["state"] == k for c in out) for k in ("yes", "claimed", "maybe", "unknown", "no")}
    bad, must_bad = [c for c in out if c["state"] == "no"], [c for c in out if c["state"] == "no" and c["must"]]
    open_ = [c for c in out if c["state"] in ("unknown", "claimed") and c["must"]]
    names = lambda cs: ", ".join(c["label"] for c in cs)
    if not bad and not open_ and rep:
        level, head = "checks-out", "Checks out on everything you want" if not n["unknown"] and not n["maybe"] else "Checks out on every must-have"
    elif must_bad:
        level, head = "no", ("Doesn't check out: " if rep else "Not a match: ") + names(bad)
    elif bad:
        level, head = "near", "Close, but not on: " + names(bad)
    elif rep:
        level, head = "open", "Nothing wrong, but still open: " + names(open_)
    else:
        level, head = "good", "Good match so far"
    rank = {"checks-out": 0, "good": 1, "open": 2, "near": 3, "no": 4}[level]
    return {"level": level, "headline": head, "checks": out, "counts": n, "total": len(out),
            "order": rank * 10000 + len(must_bad) * 1000 + len(bad) * 100 + n["unknown"] * 2 - n["yes"] - n["claimed"]}


def _day(text):
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None
