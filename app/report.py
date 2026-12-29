"""Turns Tesla's record into plain answers. No network and no storage here."""
import urllib.parse
from datetime import date

import codes as C
import vin as V

FIELDS = ("vin batterySoH batteryCapacityKwh batterySoHTimestamp make model modelYear bodyType equipmentPrice trim typeOfDrive "
          "numberOfSeats numberOfDoors paintCode interiorCode thirdRowSeatsCode decorCode wheelsCode rearSeatsName seatsName towingCode "
          "totalPrice vehicleType fuelType transmissionType numberOfGears autopilotHardwareCode autopilotSoftwareCode countryOfOrigin "
          "productionDate maxPowerInKw batteryRangeInKm").split()
IMAGE = "https://static-assets.tesla.com/v1/compositor/?"
VIEWS = [("STUD_3QTR", "Front"), ("STUD_SIDE", "Side"), ("STUD_REAR", "Rear"), ("STUD_SEAT", "Interior")]


def tidy(raw):
    """Keep only the car facts Tesla documents, so nothing about an owner could ever be stored."""
    return {k: raw[k] for k in FIELDS if raw.get(k) not in (None, "", [])}


def items(rec):
    out, seen = [], set()
    for i in rec.get("equipmentPrice") or []:
        if not isinstance(i, dict):
            continue
        code = C.norm(i.get("code"))
        name = str(i.get("name") or "").strip()[:120] or C.NAMES.get(code) or "Not named by Tesla"
        if not code and not i.get("name") or (code, name) in seen:
            continue
        seen.add((code, name))
        price = i.get("price")
        out.append({"code": code, "name": name, "price": price if isinstance(price, (int, float)) and not isinstance(price, bool) else None,
                    "group": C.group(code)})
    return out


def _date(text):
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _say(value):
    """A field that may hold a code or a name."""
    return C.NAMES.get(C.norm(value)) or str(value)


def verdicts(rec):
    """The three perks and the Autopilot computer: yes, no or unknown, each with the reason."""
    its = items(rec)
    have, names = {i["code"] for i in its}, " | ".join(i["name"].lower() for i in its)
    soft = str(rec.get("autopilotSoftwareCode") or "")
    have |= {C.norm(soft)} if C.norm(soft) in C.NAMES else set()
    out = []

    def add(key, label, status, answer, why, code=None):
        out.append({"key": key, "label": label, "status": status, "answer": answer, "why": why, "code": code})

    sc = next((c for c in ("SC04", "SC00", "SC06", "SC05", "SC01") if c in have), None)
    more = " Tesla's record can change after a sale, so this is what it says today, not what the car was sold with."
    if sc == "SC01":
        add("supercharging", "Free Supercharging", "yes", "Free for life, and it transfers",
            "SC01 is on Tesla's record. Tesla can remove it when it takes a car back, so check the car's Charging screen too.", sc)
    elif sc == "SC05":
        add("supercharging", "Free Supercharging", "no", "Free for its current owner only", "SC05 ends when the car is sold." + more, sc)
    elif sc == "SC06":
        add("supercharging", "Free Supercharging", "no", "Free for a limited time", "SC06 runs out, and it isn't for life." + more, sc)
    elif sc == "SC04":
        add("supercharging", "Free Supercharging", "no", "Pay per use", "SC04 is on Tesla's record." + more, sc)
    elif sc == "SC00":
        add("supercharging", "Free Supercharging", "no", "No Supercharger access", "SC00 is on Tesla's record." + more, sc)
    else:
        add("supercharging", "Free Supercharging", "unknown", "Not in the record", "Tesla's record gives no Supercharging code for this car.")

    low = names + " | " + soft.lower()
    bought = next((c for c in ("APF2", "APPF") if c in have), None)
    if bought == "APPF" and "APFB" in have:
        add("fsd", "Full Self-Driving, bought", "unknown", "Bought once, may be gone",
            "APPF shows it was bought, but the activated code is missing. Check Additional Vehicle Information on the car's screen.", bought)
    elif bought or "full self-driving capability" in names:
        add("fsd", "Full Self-Driving, bought", "yes", "Bought",
            f"{bought or 'Its name'} is on Tesla's record. Check that the car's screen says Included Package, since Tesla has removed it from some cars.", bought)
    elif "subscri" in low and "driving" in low:
        add("fsd", "Full Self-Driving, bought", "no", "Subscription only", "Tesla's record names a subscription, which ends with the owner.")
    elif have & {"APPB", "APBS", "APB1", "APF0", "APF1", "APFB", "APPA"} or "autopilot" in names:
        pack = "Enhanced Autopilot" if have & {"APPB"} else "Autopilot"
        add("fsd", "Full Self-Driving, bought", "no", f"Not bought, {pack} only", "Tesla's record lists the Autopilot package and no Full Self-Driving purchase.")
    else:
        add("fsd", "Full Self-Driving, bought", "unknown", "Not in the record", "Tesla's record says nothing about it.")

    if "CPF1" in have:
        add("connectivity", "Premium Connectivity", "yes", "On the record",
            "CPF1 is on Tesla's record. It doesn't say whether it's for life, so check that the car's screen says Included.", "CPF1")
    elif "CPF0" in have:
        add("connectivity", "Premium Connectivity", "no", "Standard only", "CPF0 is on Tesla's record.", "CPF0")
    else:
        add("connectivity", "Premium Connectivity", "unknown", "Not in the record", "Tesla's record says nothing about it.")

    comp = computer(rec)
    add("computer", "Autopilot computer", "info" if comp else "unknown", comp or "Not in the record",
        "From Tesla's record. A computer swapped by someone other than Tesla wouldn't show." if comp else "Tesla's record doesn't say which one it has.",
        next((c for c in ("AP04", "APH4", "APH3", "APH2", "APH1") if c in have), None))
    return out


def computer(rec):
    have = {i["code"] for i in items(rec)}
    raw = str(rec.get("autopilotHardwareCode") or "")
    have.add(C.norm(raw))
    for code, text in (("AP04", "Hardware 4"), ("APH4", "Hardware 3"), ("APH3", "Hardware 2.5"), ("APH2", "Hardware 2"), ("APH1", "Hardware 1")):
        if code in have:
            return text
    return raw[:60] or None


def package(rec):
    have = {i["code"] for i in items(rec)}
    for code in ("APF2", "APPF", "APPB", "APBS", "APB1"):
        if code in have:
            return next(i["name"] for i in items(rec) if i["code"] == code)
    return None


def pictures(rec, model):
    """Tesla's own drawings of a car with these codes. The browser asks Tesla for them; nothing is copied here."""
    short = V.IMAGE_MODEL.get(model)
    if not short:
        return [], []
    have = [i["code"] for i in items(rec) if i["code"]]
    for k in ("paintCode", "wheelsCode", "interiorCode", "decorCode"):
        c = C.norm(rec.get(k))
        if c in C.NAMES and c not in have:
            have.append(c)
    look = [c for c in have if C.group(c) in ("Paint and roof", "Wheels and tires", "Interior and seats", "Model and trim", "Battery and drive")
            or c.startswith(("SU", "BC", "SLR", "X0", "DR"))]
    guessed = []

    def need(prefixes, code, what):
        if not any(c.startswith(prefixes) for c in look):
            look.append(code)
            guessed.append(what)
    views = VIEWS
    if short in ("ms", "mx"):
        built, year = _date(rec.get("productionDate")), str(rec.get("modelYear") or "")
        old = short == "ms" and not {"MI01", "MI02", "MI03", "MI04"} & set(have) and ("MI00" in have or (built < date(2016, 4, 12) if built else year < "2017"))
        if old:       # Tesla's drawings of the first body style break with MI00 in the list, and from the rear
            look = [c for c in look if c != "MI00"]
            views = [w for w in VIEWS if w[1] != "Rear"]
        elif not any(c.startswith("MI") for c in look):
            look.append("MI01")
        if short == "mx":  # Tesla no longer draws the inside of these
            views = [w for w in VIEWS if w[1] != "Interior"]
        need(("PB", "PM", "PN", "PP", "PR"), "PPSW", "paint")
        need(("WT1", "WTA", "WTD", "WTS", "WTT", "WTU", "WTH", "WT2", "WX", "WS"), "WT20" if short == "mx" else "WT19" if old else "WTAS", "wheels")
        need(("IN", "IB", "IV", "QT", "QV", "QL"), "INBPB", "interior")
        if short == "ms":
            need(("RF",), "RFPO", "roof")
    q = lambda view: IMAGE + urllib.parse.urlencode({"model": short, "view": view, "size": 1440, "bkba_opt": 1,
                                                     "options": ",".join("$" + c for c in look[:80])}, safe="$,")
    return [{"view": label, "url": q(view)} for view, label in views], guessed


def warranty(rec, model, year):
    built = _date(rec.get("productionDate"))
    if not built:
        return []

    def plus(n):
        try:
            return built.replace(year=built.year + n)
        except ValueError:
            return built.replace(year=built.year + n, day=28)
    if model in ("Model S", "Model X"):
        miles = "no mileage limit" if built < date(2020, 1, 1) else "150,000 miles"
    elif model == "Model 3" and "rear" in str(rec.get("typeOfDrive", "")).lower() + str(rec.get("trim", "")).lower() and "long" not in str(rec.get("trim", "")).lower():
        miles = "100,000 miles"
    elif model in ("Model 3", "Model Y"):
        miles = "120,000 miles, or 100,000 on the shorter-range versions"
    else:
        miles = "see Tesla"
    return [{"name": "Basic", "until": plus(4).isoformat(), "miles": "50,000 miles"},
            {"name": "Battery and drive unit", "until": plus(8).isoformat(), "miles": miles}]


def money(n):
    return f"${n:,.0f}" if isinstance(n, (int, float)) and not isinstance(n, bool) else None


def report(vin, rec):
    d = V.decode(vin)
    its = items(rec)
    num = lambda k, unit="": f"{rec[k]}{unit}" if rec.get(k) is not None else None
    by = {}
    for i in its:
        by.setdefault(i["group"], []).append(i)
    find = lambda *pre: next((i["name"] for i in its if i["code"].startswith(pre)), None)
    paint = rec.get("paintCode") and _say(rec["paintCode"]) or next((i["name"] for i in its if i["code"][:2] in ("PB", "PM", "PN", "PP", "PR") and i["group"] == "Paint and roof"), None)
    facts = [("Trim", rec.get("trim")), ("Model year", rec.get("modelYear") or d["year"]), ("Built", str(rec.get("productionDate") or "")[:10] or None),
             ("Drive", rec.get("typeOfDrive") or d["drive"]), ("Paint", paint), ("Roof", find("RF")),
             ("Wheels", rec.get("wheelsCode") and _say(rec["wheelsCode"]) or find("WT", "W3", "W4", "WY")),
             ("Interior", rec.get("interiorCode") and _say(rec["interiorCode"])), ("Decor", rec.get("decorCode") and _say(rec["decorCode"])),
             ("Seats", rec.get("seatsName")), ("Rear seats", rec.get("rearSeatsName")),
             ("Third row", rec.get("thirdRowSeatsCode") and _say(rec["thirdRowSeatsCode"])), ("Number of seats", num("numberOfSeats")),
             ("Doors", num("numberOfDoors")), ("Body", rec.get("bodyType")), ("Tow package", rec.get("towingCode") and _say(rec["towingCode"])),
             ("Autopilot package", package(rec)), ("Range when new", rec.get("batteryRangeInKm") and _range(rec["batteryRangeInKm"])),
             ("Peak power", num("maxPowerInKw", " kW")), ("Gears", num("numberOfGears")), ("Transmission", rec.get("transmissionType")),
             ("Fuel", rec.get("fuelType")), ("Built in", rec.get("countryOfOrigin") or d["country"]), ("Vehicle type", rec.get("vehicleType"))]
    pics, guessed = pictures(rec, d["model"])
    return {"vin": vin, "model": d["model"], "year": rec.get("modelYear") or d["year"], "title": " ".join(str(x) for x in (rec.get("modelYear") or d["year"], d["model"], rec.get("trim")) if x),
            "verdicts": verdicts(rec), "facts": [[k, str(v)[:160]] for k, v in facts if v not in (None, "")],
            "battery": {"health": rec.get("batterySoH"), "capacity": rec.get("batteryCapacityKwh"), "measured": str(rec.get("batterySoHTimestamp") or "")[:10] or None},
            "price": money(rec.get("totalPrice")), "warranty": warranty(rec, d["model"], d["year"]),
            "equipment": [{"group": g, "items": by[g]} for g in C.ORDER if g in by], "pictures": pics, "guessed": guessed}


def _range(km):
    try:
        return f"{float(km) * 0.621371:.0f} miles ({float(km):.0f} km)"
    except (TypeError, ValueError):
        return str(km)


def short(vin, rec):
    """One line for a list."""
    r = report(vin, rec)
    v = {x["key"]: x for x in r["verdicts"]}
    return {"vin": vin, "title": r["title"], "paint": dict(map(tuple, r["facts"])).get("Paint"), "built": dict(map(tuple, r["facts"])).get("Built"),
            **{k: {"status": v[k]["status"], "answer": v[k]["answer"], "code": v[k]["code"]} for k in v}}
