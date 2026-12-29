"""What the page and Claude can both do with the found cars. It never calls anything outside this server."""
import re
from datetime import datetime

import match as M
import vin as V
from store import Problem


class Service:
    def __init__(self, store):
        self.store = store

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
        want = self.store.want(person)
        return sorted((found_view(f, want) for f in self.store.found(vin, dismissed)), key=lambda c: (c["match"]["order"], c["ad"].get("price") or 10**9))


TEXTS = {"vin_from": 40, "model": 30, "trim": 40, "paint": 60, "interior": 60, "options": 600, "autopilot": 80, "computer": 40, "mcu": 40, "title_status": 60, "accidents": 120, "seller": 80,
         "location": 120, "marketplace": 40, "link": 600, "found": 10, "seen": 10, "note": 800, "why": 500}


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


def found_view(f, want):
    ad, bad = f["ad"], vin_problem(f["vin"])
    d = {} if bad else V.decode(f["vin"])
    title = " ".join(str(x) for x in (ad.get("year") or d.get("year"), ad.get("model") or d.get("model"), ad.get("trim")) if x) or "Unknown car"
    m = M.match(want, ad, f["vin"])
    if ad.get("not_a_match"):
        m = {**m, "level": "no", "headline": "Not a match", "order": m["order"] + 10**6}
    return {**f, "title": title, "vin_problem": bad, "miles_away": M.distance(want.get("home"), ad.get("location")), "home": want.get("home"), "match": m}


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
