"""Tesla option codes: which part of the car each belongs to, and names for the ones that matter.
Tesla's own name in the record always wins; these fill in where it gives none."""
import re

GROUPS = [
    ("Supercharging and charging", r"SC0\d|CH\d\d|CF0\d|CP0\d|CDM\d|HP0\d|HC0\d|AD\w+|UM0\d"),
    ("Autopilot and Full Self-Driving", r"AP\w\w?\w?|DA0\d|TP0\d|RA0\d|US0\d"),
    ("Connectivity and audio", r"CPF\d|AU\w\w|TCU\d|X003|X004|X013|X014|X039|X040|VC0\d"),
    ("Battery and drive", r"BT\w\w?|BR0\d|BP0\d|DV[24]W|DU0\d|FD\w\w|RD\w\w|PX\w\w|PBT85|PF0\d|ACL1|RNG\d|RU00|FM\w+"
                          r"|I3\dM|X02[458]|X029|SPT\w+|TSHP|HP3\d|P85D"),
    ("Model and trim", r"MD[L]\w|MT\w+|MI0\d|MS0\d|MX\d\d|MY0\d|M30\d|TM0\w|BG3\d"),
    ("Paint and roof", r"P(?:BCW|BSB|MAB|MBL|MMB|MMR|MNG|MSG|MSS|MTG|N0\d|PMR|PSB|PSR|PSW|PTI|R0\d)|COL\d|RF\w\w|PA00|WR0\d"),
    ("Wheels and tires", r"W[TXYSR3-4]\w+|WPF\d|TI\w\w|TX\d\d|TY\w\w|TS\d0|T3\w\w?|CPW1"),
    ("Interior and seats", r"I[BCDNLPVWX]\w+|Q\w{3}|S\d\d\w|S3P\w|S42\w|FR0\d|SR0\d|ST\w\w\w?|CC\d\d|TR\w\w|RS3H|RSF\d|UT\w\w"
                           r"|PI0\d|PRM\w+|LT\w\w|LP0\d|ME0\d|YF\w\w|AF0\d|X043|X044|DSH\w|FC\w\w|CW0\d|AL03|PS0\d|ILF\d"),
    ("Suspension, brakes and body", r"SU\w\w|BC\w\w|FBB\w|RBM\w|PC3\d|TW0\d|AH00|SLR\d|X0\d\d|HL\d\d|FG\w\w|RL\d\d|GL\w\w|SP0\d|HM3\d|DR[LR]H|RE\w\w|CO[A-Z]{2}|PK00|BS0\d"),
]
_GROUPS = [(n, re.compile(rf"(?:{r})\Z")) for n, r in GROUPS]
OTHER = "Everything else"
ORDER = [n for n, _ in GROUPS] + [OTHER]

NAMES = {
    "SC00": "No Supercharger access", "SC01": "Free unlimited Supercharging", "SC04": "Pay per use Supercharging",
    "SC05": "Free unlimited Supercharging, first owner only", "SC06": "Free Supercharging for a limited time",
    "APPF": "Full Self-Driving Capability", "APF2": "Full Self-Driving, activated", "APFB": "Full Self-Driving hardware",
    "APPB": "Enhanced Autopilot", "APBS": "Autopilot", "APB1": "Autopilot with convenience features",
    "APF0": "Autopilot firmware, base", "APF1": "Autopilot firmware, enhanced",
    "APH1": "Autopilot computer 1.0", "APH2": "Autopilot computer 2.0", "APH3": "Autopilot computer 2.5",
    "APH4": "Autopilot computer 3.0", "AP04": "Autopilot computer 4.0",
    "CPF0": "Standard Connectivity", "CPF1": "Premium Connectivity",
    "VC00": "Touchscreen computer, Intel Atom", "VC01": "Touchscreen computer, AMD Ryzen",
    "BT60": "60 kWh battery", "BT70": "70 kWh battery", "BT85": "85 kWh battery", "BTX4": "90 kWh battery",
    "BTX5": "75 kWh battery", "BTX6": "100 kWh battery", "BTX7": "75 kWh battery", "BTX8": "75 kWh battery",
    "BP00": "No Ludicrous", "BP01": "Ludicrous speed upgrade", "BP02": "Uncorked acceleration",
    "DV2W": "Rear-wheel drive", "DV4W": "All-wheel drive", "MI00": "First-generation body", "MI01": "2016 facelift body",
    "PBCW": "Solid White", "PBSB": "Solid Black", "PMAB": "Anza Brown Metallic", "PMBL": "Obsidian Black Metallic",
    "PMMB": "Monterey Blue Metallic", "PMMR": "Red Multi-Coat", "PMNG": "Midnight Silver Metallic", "PMSG": "Green Metallic",
    "PMSS": "San Simeon Silver Metallic", "PMTG": "Dolphin Grey Metallic", "PN00": "Quicksilver", "PN01": "Stealth Grey",
    "PPMR": "Red Multi-Coat", "PPSB": "Deep Blue Metallic", "PPSR": "Signature Red", "PPSW": "Pearl White Multi-Coat",
    "PPTI": "Titanium Metallic", "PR00": "Midnight Cherry Red", "PR01": "Ultra Red",
    "RFBC": "Body-color roof", "RFBK": "Black roof", "RFFG": "Glass roof", "RFFR": "Fixed glass roof", "RFPO": "Panoramic glass roof",
    "RFP2": "Sunroof", "RFPX": "Glass roof", "RF3G": "Glass roof",
    "WT19": '19" wheels', "WTAB": '21" Black Arachnid wheels', "WTAS": '19" Silver Slipstream wheels',
    "WTDS": '19" Grey Slipstream wheels', "WTD2": '19" Sonic Carbon Slipstream wheels', "WTTB": '19" Cyclone wheels',
    "WTTG": '19" Cyclone wheels', "WTTC": '21" Sonic Carbon Twin Turbine wheels', "WTSP": '21" Turbine wheels',
    "WTSG": '21" Turbine wheels', "WTSS": '21" Turbine wheels', "WT20": '20" Silver Slipstream wheels',
    "WT22": '22" Silver Turbine wheels', "WTUT": '22" Onyx Black wheels', "WTSC": '20" Sonic Carbon wheels',
    "WTHX": '20" Turbine wheels', "W38B": '18" Aero wheels', "W39B": '19" Sport wheels', "WY19B": '19" Sport wheels',
    "INBPP": "Black interior", "INBPB": "Black interior", "INBFP": "Classic black interior", "INBPW": "White seats", "INBTB": "Multi-pattern black interior",
    "INBBW": "White interior", "INLPC": "Cream interior", "INLPP": "Black interior, light headliner", "INWPT": "Tan interior",
    "INFBP": "Black premium interior", "IDCF": "Carbon fiber decor", "IDBA": "Dark ash wood decor", "IDBO": "Figured ash wood decor",
    "IDOK": "Oak decor", "IDOM": "Matte obeche wood decor", "IDOG": "Gloss obeche wood decor", "IDPB": "Piano black decor",
    "IDLW": "Lacewood decor", "IDHM": "Matte obeche wood decor", "SU00": "Standard suspension", "SU01": "Smart air suspension",
    "SU3C": "Coil spring suspension", "AF00": "No HEPA filter", "AF02": "HEPA filter", "AU00": "Standard audio",
    "AU01": "Ultra High Fidelity Sound", "CW00": "No cold weather package", "CW02": "Cold weather package",
    "PI00": "No premium interior package", "PI01": "Premium upgrades package", "TR00": "No third-row seats", "TR01": "Rear-facing third-row seats",
    "CH00": "40 amp charger", "CH01": "Dual chargers, 80 amp", "CH04": "72 amp charger", "CH05": "48 amp charger",
    "BR00": "No battery limit", "BR03": "Battery limited to 60 kWh", "BR05": "Battery limited to 75 kWh",
}


def norm(code):
    return re.sub(r"[^A-Z0-9]", "", str(code or "").upper())[:8]


def group(code):
    for name, rx in _GROUPS:
        if rx.match(code):
            return name
    return OTHER
