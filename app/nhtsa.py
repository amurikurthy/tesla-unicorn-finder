"""Free federal data: the VIN build record and recalls. No key, no account."""
import urllib.parse
from datetime import datetime

from tesla import http

BUILD = [("Make", "Make"), ("Model", "Model"), ("ModelYear", "Model year"), ("Trim", "Trim"), ("Series", "Series"),
         ("BodyClass", "Body"), ("Doors", "Doors"), ("DriveType", "Drive"), ("EVDriveUnit", "Drive unit"),
         ("EngineModel", "Motor"), ("ElectrificationLevel", "Power"), ("BatteryType", "Battery"), ("BatteryKWh", "Battery kWh"),
         ("GVWR", "Weight class"), ("CurbWeightLB", "Curb weight, lb"), ("Seats", "Seats"), ("SeatRows", "Seat rows"),
         ("PlantCity", "Plant city"), ("PlantState", "Plant state"), ("PlantCountry", "Plant country"), ("Manufacturer", "Manufacturer"),
         ("VehicleType", "Vehicle type"), ("AirBagLocFront", "Front airbags"), ("AirBagLocSide", "Side airbags"),
         ("AirBagLocKnee", "Knee airbags"), ("AirBagLocCurtain", "Curtain airbags"), ("SeatBeltsAll", "Seat belts")]


def build_record(vin, year, get=http):
    st, js = get("GET", f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}?format=json&modelyear={year or ''}", timeout=10)
    row = (js.get("Results") or [None])[0] if st == 200 and isinstance(js, dict) else None
    if not isinstance(row, dict):
        raise ValueError("no build record")
    return [[label, str(row[k])[:200]] for k, label in BUILD if str(row.get(k) or "").strip() not in ("", "Not Applicable")]


def recalls(model, year, get=http):
    q = urllib.parse.urlencode({"make": "tesla", "model": model.lower(), "modelYear": year})
    st, js = get("GET", f"https://api.nhtsa.gov/recalls/recallsByVehicle?{q}", timeout=10)
    rows = js.get("results") if isinstance(js, dict) else None
    if st != 200 or not isinstance(rows, list):
        raise ValueError("no recall list")
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        when = str(r.get("ReportReceivedDate") or "")
        try:
            when = datetime.strptime(when, "%d/%m/%Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
        out.append({"id": str(r.get("NHTSACampaignNumber") or "")[:20], "date": when[:20], "part": str(r.get("Component") or "")[:200],
                    "summary": str(r.get("Summary") or "")[:1500], "risk": str(r.get("Consequence") or "")[:800],
                    "fix": str(r.get("Remedy") or "")[:800], "software": bool(r.get("overTheAirUpdate")),
                    "park": bool(r.get("parkIt") or r.get("parkOutSide"))})
    return sorted(out, key=lambda r: r["date"], reverse=True)
