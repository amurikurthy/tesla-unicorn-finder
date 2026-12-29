"""Made-up cars and a stand-in for Tesla and NHTSA. The VINs pass the check digit, but Z in the fifth place was never used,
so none of them can be a real car."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import vin as V  # noqa: E402


def make(first8, year, plant, serial):
    body = f"{first8}0{year}{plant}{serial:06d}"
    return body[:8] + V.check_digit(body) + body[9:]


GOOD = make("5YJSZ9Z2", "H", "F", 175000)       # 2017 Model S, all three perks
PLAIN = make("5YJSZ9Z2", "G", "F", 160000)      # 2016 Model S, pay per use, no FSD
LATE = make("5YJSZ9Z2", "H", "F", 220000)       # 2017 Model S, built too late
EARLY = make("5YJSZ9Z1", "D", "F", 11111)       # 2013 Model S
SUV = make("5YJXZ9Z2", "G", "F", 2222)          # 2016 Model X
THREE = make("5YJ3Z9ZA", "N", "F", 333333)      # 2022 Model 3


def item(code, name="", price=0):
    return {"code": "$" + code, "name": name, "price": price}


RECORDS = {
    GOOD: {"vin": GOOD, "model": "ms", "modelYear": 2017, "trim": "100D", "typeOfDrive": "AWD", "paintCode": "Deep Blue Metallic", "interiorCode": "INBPB",
           "wheelsCode": "WTAS", "decorCode": "IDCF", "numberOfSeats": 5, "numberOfDoors": 4, "productionDate": "2016-12-28T00:00:00Z", "totalPrice": 112200,
           "batteryRangeInKm": 539, "batterySoH": "93%", "batteryCapacityKwh": "98.4kWh", "batterySoHTimestamp": "2026-11-30T00:00:00Z", "autopilotHardwareCode": "APH4",
           "ownerName": "must never be stored", "equipmentPrice": [
               item("SC01", "Free Unlimited Supercharging"), item("APPF", "Full Self-Driving Capability", 3000), item("APF2"), item("APPB", "Enhanced Autopilot", 5000),
               item("APH4"), item("CPF1"), item("MI01"), item("BTX6", "100 kWh Battery"), item("DV4W"), item("PPSB", "Deep Blue Metallic Paint", 1000), item("RFPO", "All Glass Panoramic Roof", 1500),
               item("WTAS", '19" Silver Slipstream Wheels'), item("INBPB", "Black Premium Interior", 3300), item("IDCF", "Carbon Fiber Decor", 250), item("SU01", "Smart Air Suspension", 2500),
               item("AU01", "Ultra High Fidelity Sound", 2500), item("CW02", "Subzero Weather Package", 1000), item("ZZ99")]},
    PLAIN: {"vin": PLAIN, "modelYear": 2016, "trim": "75D", "paintCode": "Pearl White", "productionDate": "2016-09-20", "equipmentPrice": [item("SC04"), item("APBS"), item("CPF0"), item("APH1")]},
    SUV: {"vin": SUV, "modelYear": 2016, "trim": "90D", "productionDate": "2016-06-01", "equipmentPrice": [item("SC05"), item("PMNG"), item("WT20")]},
    EARLY: {"vin": EARLY, "modelYear": 2013, "trim": "60", "productionDate": "2013-05-05", "equipmentPrice": [item("SC01"), item("PMSS"), item("WT19"), item("MI00"), item("QTPB")]},
}


class Fake:
    """Stands in for every outside call. `mode` maps a VIN to an error."""
    def __init__(self):
        self.calls, self.mode, self.bad_ids, self.hold = [], {}, set(), None
        self.partner = self.hosted = self.options = None

    def __call__(self, method, url, headers=None, form=None, timeout=30, js=None):
        self.calls.append((method, url))
        if "partner_accounts" in url:
            return self.partner(method, url, js)
        if "/.well-known/" in url:
            return self.hosted(url)
        if "oauth2" in url:
            if form["client_id"] in self.bad_ids:
                return 401, {"error": "invalid_client"}
            return 200, {"access_token": "tok-" + form["client_id"], "expires_in": 3600}
        m = re.search(r"/dx/vehicles/options\?vin=([A-Z0-9]{17})$", url)
        if m:
            return self.options(m[1], headers)
        m = re.search(r"/vehicles/([A-Z0-9]{17})/specs", url)
        if m:
            if self.hold:
                self.hold()
            mode = self.mode.get(m[1])
            if mode == "timeout":
                raise OSError("timed out")
            if mode:
                return mode, {"error": "x"}
            return (200, {"response": RECORDS[m[1]]}) if m[1] in RECORDS else (404, None)
        if "vpic" in url:
            return 200, {"Results": [{"Make": "TESLA", "Model": "Model S", "PlantCity": "FREMONT", "ErrorText": "0"}]}
        if "recalls" in url:
            return 200, {"results": [{"NHTSACampaignNumber": "00V000", "Component": "SAMPLE PART", "Summary": "A <b>sample</b> recall.", "Consequence": "None.", "Remedy": "A fix.", "ReportReceivedDate": "13/01/2023", "overTheAirUpdate": True}]}
        raise AssertionError(url)

    def specs(self):
        return sum("/specs" in u for _, u in self.calls)


WANT = {"home": "Springfield, IL", "models": ["Model S"], "years": [2016, 2017], "trims": ["100D", "90D", "75D"], "performance_cars": False, "free_supercharging": True,
        "fsd_bought": True, "premium_connectivity": True, "computers": ["2.5", "3"], "price": 20000, "price_top_car": 25000, "top_car_trims": ["100D"], "top_car_miles": 60000,
        "paint": ["blue", "gray"], "paint_maybe": ["black"], "seats": ["black"], "states_out": ["AK", "HI"]}
