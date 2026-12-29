"""Whether two ads are for the same car, when no VIN settles it. Unknown is never a difference, and an unclear case is only ever a maybe."""
import re
import urllib.parse
from functools import lru_cache

import match as M
import vin as V

CLOSE, FAR, NEAR = 1500, 5000, 60     # miles on the car that count as the same, miles that rule it out, and how close two towns are
_TRACK = re.compile(r"utm_|fbclid|gclid|msclkid|ref$|ref_|referral|source$|src$|share|session|tracking|campaign|hash$|_trk|_skw|mkcid|mkrid|mkevt|amdata|var$", re.I)


def link_key(link):
    """One spelling for an ad's address, without the parts that change with every visit."""
    try:
        u = urllib.parse.urlsplit(str(link or "").strip())
    except ValueError:
        return None
    host = re.sub(r"^(?:www|m|web|mobile|touch|mbasic)\.", "", (u.hostname or "").lower())
    if not host:
        return None
    path = re.sub(r"/+$", "", u.path)
    item = re.search(r"/marketplace/(?:\w+/)?item/(\d+)", path) if host.endswith("facebook.com") else re.search(r"/itm/(?:[^/]+/)?(\d{9,})", path) if ".ebay." in "." + host else None
    if item:
        return f"{host}/{item[1]}"
    q = sorted((k, v) for k, v in urllib.parse.parse_qsl(u.query) if not _TRACK.match(k))
    return host + path + ("?" + urllib.parse.urlencode(q) if q else "")


@lru_cache(20000)
def _trim(text, model):
    if model in ("Model S", "Model X", None) and M.trim(text):
        return M.trim(text)
    low = str(text or "").lower()
    return next((n for n, rx in (("performance", r"performance"), ("plaid", r"plaid"), ("long range", r"long range|\blr\b"), ("standard", r"standard|\bsr\b|sr\+|\brwd\b|rear")) if re.search(rx, low)), None)


_shade = lru_cache(20000)(M.shade)


def facts(ad, vin=None):
    """What identifies a car, each in one spelling, or None. Price isn't here: a price drop doesn't make it another car."""
    try:
        d = V.decode(vin)
    except V.BadVin:
        d = {}
    model = d.get("model") or ad.get("model")
    return {"model": model, "year": d.get("year") or ad.get("year"), "trim": _trim(ad.get("trim"), model), "paint": _shade(ad.get("paint")), "seats": _shade(ad.get("interior"), True),
            "miles": ad.get("miles"), "location": ad.get("location"), "computer": M.computer(ad.get("computer")), "mcu": M.computer(ad.get("mcu")),
            "fsd": ad.get("fsd"), "free_supercharging": ad.get("free_supercharging"), "premium_connectivity": ad.get("premium_connectivity")}


def _soft(k, x, y):
    """Differences that a seller's wording, or a swapped part, can explain."""
    return k in ("computer", "mcu", "fsd", "free_supercharging", "premium_connectivity") or k == "paint" and {x, y} == {"gray", "silver"} or k == "trim" and x.strip("PD") == y.strip("PD") and x[0] in "P0123456789"


def _near(a, b):
    if not a or not b:
        return None
    if M._plain(a) == M._plain(b):
        return True
    far = M.distance(a, b)
    return None if far is None else far <= NEAR


def compare(a, b):
    """same, maybe or no, for two sets of facts."""
    agree, doubt = set(), False
    for k in a:
        if k in ("miles", "location") or a[k] is None or b[k] is None:
            continue
        if a[k] == b[k]:
            agree.add(k)
        elif _soft(k, str(a[k]), str(b[k])):
            doubt = True
        else:
            return "no"
    core = len(agree & {"year", "trim", "paint", "seats"})
    if a["miles"] is None or b["miles"] is None:
        return "maybe" if core >= 3 and _near(a["location"], b["location"]) else "no"
    off = abs(a["miles"] - b["miles"])
    if off > FAR or core < 1:
        return "no"
    exact, near = off == 0 and a["miles"] % 500 != 0, _near(a["location"], b["location"])
    if {"model", "year", "trim", "paint"} <= agree and not doubt and (near and off <= (CLOSE if "seats" in agree else CLOSE // 5) or exact and near is not False):
        return "same"
    return "maybe" if exact or core >= 2 and (near or near is None and off <= CLOSE) else "no"
