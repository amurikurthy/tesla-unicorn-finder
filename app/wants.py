"""One person's want list: the choices on the Preferences page, and reading them back from its form."""
import re
from datetime import date

import match as M
from service import _whole
from store import Problem

MODELS = ["Model S", "Model X", "Model 3", "Model Y"]
TRIMS = ["60", "60D", "70", "70D", "75", "75D", "85", "85D", "90", "90D", "100D"]
COMPUTERS = [("", "Any, or none"), ("2", "Hardware 2.0"), ("2.5", "Hardware 2.5"), ("3", "Hardware 3"), ("4", "Hardware 4")]
PAINT = ["blue", "gray", "silver", "black", "white", "red", "brown", "green"]
SEATS = ["black", "white", "tan", "gray"]
MUSTS = [("free_supercharging", "Free Supercharging that transfers"), ("fsd_bought", "Full Self-Driving, bought"), ("premium_connectivity", "Premium Connectivity")]
LISTS = ("models", "years", "trims", "top_car_trims", "paint", "paint_maybe", "seats")


def choices(key, now=()):
    """What can be ticked. Anything already on the list stays, even when it isn't a usual choice."""
    usual = {"models": MODELS, "years": [str(y) for y in range(2012, date.today().year + 2)], "trims": TRIMS, "top_car_trims": TRIMS,
             "paint": PAINT, "paint_maybe": PAINT, "seats": SEATS}[key]
    return usual + [str(x) for x in now or [] if str(x) not in usual]


def oldest(computers):
    """The list of accepted computers as one choice. Newer ones always count."""
    got = [c for c in map(M.computer, computers or []) if c]
    low = min(got, key=float) if got else ""
    return low if low != "1" else ""


def read(form, now):
    """(want list, what's wrong). `form` maps a name to its list of values, `now` is the list in use. Whatever was typed comes back, so nothing has to be typed twice."""
    one = lambda k: re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", (form.get(k) or [""])[0])).strip()[:80]
    want, wrong = {}, []
    want["home"] = one("home")
    if want["home"] and not M.known_town(want["home"]):
        wrong.append(f"I don't know the town {want['home']}. Write it like Springfield, IL.")
    for k in LISTS:
        ok = choices(k, now.get(k))
        want[k] = [x for x in ok if x in (form.get(k) or [])]
    want["years"] = [int(y) if y.isdigit() else y for y in want["years"]]
    want["paint_maybe"] = [c for c in want["paint_maybe"] if c not in want["paint"]]
    for k in ("performance_cars", *(k for k, _ in MUSTS)):
        want[k] = one(k) == "1"
    low = one("computer")
    if low == oldest(now.get("computers")):
        want["computers"] = list(now.get("computers") or [])
    else:
        want["computers"] = [c for c, _ in COMPUTERS if c and float(c) >= float(low)] if low in dict(COMPUTERS) and low else []
    for k, what, top in (("price", "The price limit", 10_000_000), ("price_top_car", "The higher limit", 10_000_000), ("top_car_miles", "The mileage", 2_000_000)):
        try:
            want[k] = _whole(one(k), top) or 0
        except Problem:
            want[k] = one(k)
            wrong.append(f"{what} has to be a number, like 20000.")
    if not wrong and (want["price_top_car"] or want["top_car_miles"] or want["top_car_trims"]):
        if not (want["price"] and want["top_car_miles"] and want["top_car_trims"] and want["price_top_car"] > want["price"]):
            wrong.append("The higher limit needs a price above your usual one, at least one trim and a mileage. Leave all three empty to go without it.")
    names = [x.strip() for x in re.split(r"[,;]", one("states_out")) if x.strip()]
    if len(names) == 1 and re.fullmatch(r"[A-Za-z]{2}(?: [A-Za-z]{2})+", names[0]):
        names = names[0].split()
    want["states_out"] = list(dict.fromkeys(M.state(n) or n for n in names))
    for n in want["states_out"]:
        if not M.state(n):
            wrong.append(f"I don't know the state {n}. Write states like AK, HI.")
    return want, wrong
