"""What a Tesla VIN says by itself. Free, no network."""
import re
from datetime import date, timedelta

_VAL = {**{str(i): i for i in range(10)}, **dict(zip("ABCDEFGH", range(1, 9))),
        **dict(zip("JKLMN", range(1, 6))), "P": 7, "R": 9, **dict(zip("STUVWXYZ", range(2, 10)))}
_WT = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]
_YEARS = {c: 2010 + i for i, c in enumerate("ABCDEFGHJKLMNPRSTVWXY")}
_MAKERS = {"5YJ": "United States", "7SA": "United States", "7G2": "United States", "LRW": "China",
           "XP7": "Germany", "SFZ": "United Kingdom"}
_MODELS = {"S": "Model S", "3": "Model 3", "X": "Model X", "Y": "Model Y", "C": "Cybertruck", "R": "Roadster"}
_PLANTS = {"F": "Fremont, California", "A": "Austin, Texas", "C": "Shanghai, China", "B": "Berlin, Germany",
           "P": "Palo Alto, California", "N": "Reno, Nevada"}
IMAGE_MODEL = {"Model S": "ms", "Model X": "mx", "Model 3": "m3", "Model Y": "my"}


class BadVin(ValueError):
    pass


def clean(text):
    return re.sub(r"[\s\-]", "", str(text or "")).upper()


def check_digit(vin):
    n = sum(_VAL[c] * w for c, w in zip(vin, _WT)) % 11
    return "X" if n == 10 else str(n)


def decode(text):
    vin = clean(text)
    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        raise BadVin("A VIN has 17 letters and numbers, and never I, O or Q.")
    if vin[:3] not in _MAKERS:
        raise BadVin("That isn't a Tesla VIN.")
    if vin[:3] in ("5YJ", "7SA", "7G2") and check_digit(vin) != vin[8]:
        raise BadVin("One character is wrong: the VIN's check digit doesn't match.")
    model, year = _MODELS.get(vin[3], "Tesla"), _YEARS.get(vin[9])
    motor = None
    if model == "Model S" and year and 2016 <= year <= 2021:
        motor = {"1": "Rear-wheel drive", "2": "All-wheel drive", "3": "Rear-wheel drive, Performance",
                 "4": "All-wheel drive, Performance"}.get(vin[7])
    return {"vin": vin, "model": model, "year": year, "drive": motor, "country": _MAKERS[vin[:3]],
            "plant": _PLANTS.get(vin[10]), "serial": vin[11:]}


# Rounded Model S serials and the build dates seen near them, worked out from public records. Serials weren't built
# strictly in order, so an estimate is good to about a month either way.
_ANCHORS = [(157000, date(2016, 8, 31)), (168000, date(2016, 11, 11)), (173000, date(2016, 12, 16)), (184500, date(2017, 2, 19)),
            (187500, date(2017, 3, 2)), (188500, date(2017, 3, 18)), (198500, date(2017, 5, 10)), (230000, date(2017, 12, 13))]
SC01_END = date(2017, 4, 15)   # cars ordered by January 15, 2017 and delivered by about here could have it
FSD_START = date(2016, 10, 1)  # the first Autopilot computer that Full Self-Driving needs


def built_about(d):
    """(earliest, latest) build date for a Model S from its serial, either end None where the VIN can't tell."""
    if d["model"] != "Model S" or d["year"] not in (2016, 2017) or not d["serial"].isdigit() or d["country"] != "United States":
        return None, None
    n, slack = int(d["serial"]), timedelta(days=30)
    if n < _ANCHORS[0][0]:
        return None, _ANCHORS[0][1] + slack
    if n > _ANCHORS[-1][0]:
        return _ANCHORS[-1][1] - slack, None
    for (a, x), (b, y) in zip(_ANCHORS, _ANCHORS[1:]):
        if a <= n <= b:
            mid = x + (y - x) * (n - a) / (b - a)
            return mid - slack, mid + slack


def could_have_sc01(d, built=None, trim=None):
    """(yes, maybe or no, why): whether a car like this could have come with free Supercharging that transfers. Only a record confirms it."""
    if d["model"] not in ("Model S", "Model X"):
        return "no", "It only came with Model S and Model X"
    if trim and re.fullmatch(r"40", trim):
        return "maybe", "A 40 couldn't Supercharge unless it was upgraded"
    lo, hi = (built, built) if built else built_about(d)
    say = f"Built {built:%b} {built.day}, {built.year}" if built else (
        f"Built about {lo:%b %Y} to {hi:%b %Y}, going by its serial number" if lo and hi else f"Built before about {hi:%b %Y}, going by its serial number" if hi else
        f"Built after about {lo:%b %Y}, going by its serial number" if lo else f"A {d['year']}")
    if hi and hi <= SC01_END or not (lo or hi) and d["year"] and d["year"] <= 2016:
        if trim in ("60", "60D") and (d["year"] or 0) <= 2014:
            return "maybe", say + ". An early 60 only had it if Supercharging was added"
        return "yes", say + ", early enough"
    if lo and lo > SC01_END or (d["year"] or 0) >= 2018:
        return "no", say + ", probably too late"
    return "maybe", say + ", right around the cutoff"


def too_old_for_fsd(d, built=None):
    hi = built or built_about(d)[1]
    return d["model"] in ("Model S", "Model X") and bool((d["year"] and d["year"] <= 2015) or (hi and hi < FSD_START))
