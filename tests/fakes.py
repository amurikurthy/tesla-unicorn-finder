"""Made-up cars. The VINs pass the check digit, but Z in the fifth place was never used, so none of them can be a real car."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import vin as V  # noqa: E402


def make(first8, year, plant, serial):
    body = f"{first8}0{year}{plant}{serial:06d}"
    return body[:8] + V.check_digit(body) + body[9:]


GOOD = make("5YJSZ9Z2", "H", "F", 175000)       # 2017 Model S, early enough for SC01
PLAIN = make("5YJSZ9Z2", "G", "F", 160000)      # 2016 Model S
LATE = make("5YJSZ9Z2", "H", "F", 220000)       # 2017 Model S, built too late
EARLY = make("5YJSZ9Z1", "D", "F", 11111)       # 2013 Model S
SUV = make("5YJXZ9Z2", "G", "F", 2222)          # 2016 Model X
THREE = make("5YJ3Z9ZA", "N", "F", 333333)      # 2022 Model 3


# An invented want list
WANT = {"home": "Springfield, IL", "states_out": ["MT", "ME"], "models": ["Model S"], "years": [2015, 2016, 2017], "trims": ["70D", "85D", "100D"], "performance_cars": False, "free_supercharging": True,
        "fsd_bought": True, "premium_connectivity": True, "computers": ["2.5", "3"], "price": 31000, "price_top_car": 36000, "top_car_miles": 30000, "top_car_trims": ["100D"],
        "paint": ["red", "white"], "paint_maybe": ["green"], "seats": ["tan"]}
