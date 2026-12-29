"""The want list Claude keeps, one for the whole site. Checked here before it replaces the old one."""
import re

import match as M
from store import Problem, whole

MODELS = ["Model S", "Model X", "Model 3", "Model Y"]
COLORS = {"paint": ["blue", "gray", "silver", "black", "white", "red", "brown", "green"], "seats": ["black", "white", "tan", "gray"]}
COLORS["paint_maybe"] = COLORS["paint"]
YESNO = ("performance_cars", "free_supercharging", "fsd_bought", "premium_connectivity")
NUMBERS = {"price": 10_000_000, "price_top_car": 10_000_000, "top_car_miles": 2_000_000}
RULES = ("home", "states_out", "models", "years", "trims", *YESNO, "computers", *NUMBERS, "top_car_trims", "paint", "paint_maybe", "seats")


def words(x, n=40):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(x))).strip()[:n]


def names(v, what):
    """A list of short names, also when it came as one line with commas."""
    v = v.split(",") if isinstance(v, str) else v
    if not isinstance(v, list) or len(v) > 40 or any(isinstance(x, (dict, list, bool)) or x is None for x in v):
        raise Problem(f"{what} has to be a list of short names.")
    return list(dict.fromkeys(w for w in map(words, v) if w))


def one(what, value, ok):
    """The accepted spelling of a name, or a plain complaint."""
    got = next((x for x in ok if x.lower() == value.lower()), None)
    if not got:
        raise Problem(f"{what} can't be {value}. It takes: {', '.join(ok)}.")
    return got


def read(rules, now=None):
    """The whole list, checked. A home or states_out that isn't given stays as it is now. Raises a Problem that says what to change."""
    out = {}
    for k in rules:
        if k not in RULES:
            raise Problem(f"There's no rule called {words(k)}. The rules are: {', '.join(RULES)}.")
    for k in RULES:
        v = rules.get(k)
        if k in ("home", "states_out") and v is None:
            v = (now or {}).get(k)
        if v in (None, "", []):
            continue
        if k == "home":
            out[k] = words(v, 80)
            if not M.known_town(out[k]):
                raise Problem(f"I don't know the town {out[k]}. Write it like Springfield, IL.")
        elif k in YESNO:
            if not isinstance(v, bool):
                raise Problem(f"{k} has to be true or false.")
            if v or k == "performance_cars":
                out[k] = v
        elif k in NUMBERS:
            try:
                n = whole(v, NUMBERS[k])
            except Problem:
                raise Problem(f"{k} has to be a number, like 30000.")
            if n:
                out[k] = n
        else:
            v = names(v, k)
            if k == "states_out":
                if not all(map(M.state, v)):
                    raise Problem("states_out has to be a list of states, like AK, HI.")
                v = [M.state(x) for x in v]
            elif k == "models":
                v = [one("models", x if x.lower().startswith("model") else "Model " + x, MODELS) for x in v]
            elif k in COLORS:
                v = [one(k, x, COLORS[k]) for x in v]
            elif k == "years":
                if not all(re.fullmatch(r"20\d\d", x) for x in v):
                    raise Problem("years has to be a list like [2018, 2019].")
                v = [int(x) for x in v]
            elif k == "computers":
                if not all(map(M.computer, v)):
                    raise Problem('computers has to be a list like ["2.5", "3"].')
                v = [M.computer(x) for x in v]
            else:
                if not all(map(M.trim, v)):
                    raise Problem(f"{k} takes battery trims, like 75D or P85.")
                v = [M.trim(x) for x in v]
            out[k] = v
    extra = [k for k in ("price_top_car", "top_car_miles", "top_car_trims") if k in out]
    if extra and not (len(extra) == 3 and out.get("price") and out["price_top_car"] > out["price"]):
        raise Problem("Paying more for a top car takes all of these: price, a higher price_top_car, top_car_trims and top_car_miles.")
    return out
