"""How a car measures up against the want list, from its ad and its VIN. Unknown stays unknown."""
import csv
import math
import os
import re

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
    text = re.sub(r"\bD\.\s?C\.?", "DC", str(text or ""))
    m = re.match(r"\s*([^,]+),\s*([A-Za-z]{2}|[A-Za-z ]{4,20})\b", text) or re.match(r"\s*(.+?)\s+([A-Z]{2})(?:\s+\d{5})?\s*$", text)
    if not m:
        return None
    st = m[2].strip().upper()
    return next((_towns[k] for k in ((_key(n), _STATES.get(st, st)) for n in _spellings(m[1])) if k in _towns), None)


_SHORT = {"mt": "mount", "ft": "fort", "n": "north", "s": "south", "e": "east", "w": "west"}


def _spellings(name):
    """The name as written, then with short words spelled out, then without a word like Township."""
    full = re.sub(r"^(mt|ft|[nsew])\b\.?\s", lambda m: _SHORT[m[1].lower()] + " ", name.strip(), flags=re.I)
    return name, full, full + " City", re.sub(r"\s+(?:(?:charter\s+)?(?:township|twp)|city|boro(?:ugh)?)\.?$", "", full, flags=re.I)


def known_town(text):
    return _town(text) is not None


def _middle(text):
    """Roughly where a state's towns are, for a place that isn't on the list."""
    st = state_of(text) or state(text)
    at = [xy for (_, s), xy in _towns.items() if s == st] if st else []
    return at and tuple(sum(x) / len(at) for x in zip(*at))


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
    """Straight-line miles, or None when a town isn't on the list."""
    return _miles(_town(home), _town(place))


def rough_distance(home, place):
    """Miles to the middle of the state's towns, for when only the state is known."""
    return _miles(_town(home), _middle(place))


def _miles(a, b):
    if not a or not b:
        return None
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return round(3959 * 2 * math.asin(math.sqrt(h)))


_HURT = r"(?:accidents?|damages?|collisions?|incidents?)"


def accidents(text):
    """yes when nothing happened, no when something did or the words disagree, unknown when they don't say."""
    low = str(text or "").strip().lower()
    if not low or re.match(r"unknown|not (?:stated|known|shown|given|disclosed|mentioned)|no (?:info|information|data|report|mention)\b|n/?a$|\?", low):
        return "unknown"
    left = re.sub(rf"\b(?:no|zero|0|without|never had)\s+(?:(?:an|any|known|reported|prior|previous)\s+)*{_HURT}(?:\s*(?:or|and|,|/)\s*{_HURT})*(?:\s+(?:history|reported))?", "CLEAN", low)
    left = re.sub(r"\bnone(?:\s+(?:reported|known|found|listed|shown|disclosed))?\b|\bclean\s+(?:vehicle\s+)?(?:history|carfax|autocheck|record|report|title)\b|\baccident[- ]free\b|^(?:no|zero|0|false|clean)$", "CLEAN", left)
    return "yes" if "CLEAN" in left and not re.search(rf"{_HURT}|repair|salvage|rebuilt|total|flood|hail|wreck|crash|struck|minor|major|reported", left) else "no"


def _plain(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


# -- the match
def match(want, ad, vin):
    """{checks, headline, ...}. States: yes, claimed (only the ad says so), maybe, unknown, no."""
    try:
        d = V.decode(vin)
    except V.BadVin:
        d = {}
    out, t = [], trim(ad.get("trim"))

    def add(key, label, state, text, must=False):
        out.append({"key": key, "label": label, "state": state, "text": text, "must": must})

    def perk(key, label):
        said = ad.get(key)
        add(key, label, *{True: ("claimed", "The ad says so, and a VIN check can confirm it"), False: ("no", "The ad says no")}.get(said, ("unknown", "Only a VIN check can settle it")), True)

    if want.get("free_supercharging"):
        perk("free_supercharging", "Free Supercharging")
        if d:
            add("built", "Build date", *V.could_have_sc01(d, t), True)
    if want.get("fsd_bought"):
        if d and V.too_old_for_fsd(d):
            add("fsd", "FSD, bought", "no", "Built before the Autopilot computer that FSD needs" + (", though the ad claims it" if ad.get("fsd") else ""), True)
        else:
            perk("fsd", "FSD, bought")
    if want.get("premium_connectivity"):
        perk("premium_connectivity", "Premium Connectivity")
    if want.get("computers"):
        got = computer(ad.get("computer"))
        if not got:
            add("computer", "Autopilot computer", "unknown", "The ad doesn't say", True)
        else:
            ok = [computer(x) for x in want["computers"]]
            add("computer", "Autopilot computer", "yes" if got in ok or float(got) > max(map(float, ok)) else "no", f"Hardware {got}, the ad says", True)
    mcu = computer(ad.get("mcu"))
    if mcu:
        add("mcu", "Touchscreen", "maybe" if mcu == "1" else "yes", f"MCU{mcu}" + (", a swap you can do" if mcu == "1" else "") + ", the ad says")
    model, year = d.get("model") or ad.get("model"), d.get("year") or ad.get("year")
    if want.get("models"):
        add("model", "Model", "unknown" if not model else "yes" if model in want["models"] else "no", str(model or "Unknown"), True)
    if want.get("years"):
        add("year", "Year", "unknown" if not year else "yes" if str(year) in map(str, want["years"]) else "no", str(year or "Unknown"), True)
    if t and t.startswith("P") and want.get("performance_cars") is False:
        add("trim", "Trim", "no", f"{t}, a performance car", True)
    elif want.get("trims"):  # a P90D counts as a 90D for someone who takes performance cars
        add("trim", "Trim", "unknown" if not t else "yes" if t in want["trims"] or t.lstrip("P") in want["trims"] else "no", t or str(ad.get("trim") or "Not stated"))
    price, miles = ad.get("price"), ad.get("miles")
    if want.get("price"):
        top = want.get("price_top_car") or 0
        if price is None:
            add("price", "Price", "unknown", "Not stated")
        elif price <= want["price"]:
            add("price", "Price", "yes", f"${price:,}, within ${want['price']:,}")
        elif price <= top and t in (want.get("top_car_trims") or []) and miles is not None and miles <= (want.get("top_car_miles") or 0):
            add("price", "Price", "yes", f"${price:,}, allowed for a low-mileage {t}")
        elif price <= top and (miles is None or not t):
            add("price", "Price", "maybe", f"${price:,}, only for a low-mileage top trim")
        else:
            add("price", "Price", "no", f"${price:,}, over your limit")
    if want.get("paint") or want.get("paint_maybe"):
        raw = ad.get("paint")
        s = shade(raw)
        add("paint", "Paint", "unknown" if not s else "yes" if s in (want.get("paint") or []) else "maybe" if s in (want.get("paint_maybe") or []) else "no",
            (str(raw) if raw else "Not stated") + (", at the right price" if s in (want.get("paint_maybe") or []) and s not in (want.get("paint") or []) else ""))
    if want.get("seats"):
        raw = ad.get("interior")
        s = shade(raw, True)
        add("seats", "Seats", "unknown" if not s else "yes" if s in want["seats"] else "no", str(raw or "Not stated"))
    if want.get("states_out") and state_of(ad.get("location")) in want["states_out"]:
        add("place", "Location", "no", f"In {state_of(ad['location'])}, a state you leave out")

    if ad:
        said = str(ad.get("title_status") or "")
        clean = re.search(r"\bclean\b", said, re.I) and not re.search(r"\bnot\b|rebuilt|salvage", said, re.I)
        add("title", "Title", "unknown" if not said else "yes" if clean else "no", said or "Not stated")
        said = str(ad.get("accidents") or "")
        add("accidents", "Accidents", accidents(said), said or "Not stated")

    n = {k: sum(c["state"] == k for c in out) for k in ("yes", "claimed", "maybe", "unknown", "no")}
    bad, must_bad = [c for c in out if c["state"] == "no"], [c for c in out if c["state"] == "no" and c["must"]]
    names = ", ".join(c["label"] for c in bad)
    if must_bad:
        rank, level, head = 2, "no", "Not a match: " + names
    elif bad:
        rank, level, head = 1, "near", "Close, but not on: " + names
    else:
        rank, level, head = 0, "good", "Good match so far"
    return {"level": level, "headline": head, "checks": out, "counts": n, "total": len(out),
            "order": rank * 10000 + len(must_bad) * 1000 + len(bad) * 100 + n["unknown"] * 2 - n["yes"] - n["claimed"]}

