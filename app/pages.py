"""The web pages. Everything from outside goes through e()."""
import html
import json
import re
import urllib.parse
from datetime import datetime

import draw
import match as M

SITE = "Tesla Unicorn Finder"
DARK = "html{background:#111719;color:#dce3e1;color-scheme:dark}"   # in the page itself, so nothing light shows while the stylesheet loads
_SVG = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">{}</svg>'
ICON = {"good": _SVG.format('<path d="M3 8.5l3.2 3.2L13 4.8"/>'), "warn": _SVG.format('<path d="M8 2.2L14.4 13.4H1.6zM8 6.6v2.8M8 11.6v.01" stroke-width="1.7"/>'), "unk": "?"}
CROSS = _SVG.format('<path d="M4 4l8 8M12 4l-8 8"/>')
# Three colors everywhere: green is good, orange is a concern, gray is unknown.
LOOK = {"yes": "good", "no": "warn", "maybe": "warn", "unknown": "unk", "claimed": "unk"}
SAY = {"good": "Good", "warn": "Concern", "unk": "Unknown"}
FIT = {"good": "good", "near": "warn", "no": "warn"}
CHECK = "https://sc01check.com/"      # where the person takes a VIN themselves. This site never calls it


def icon(look):
    return f'<i class="{look}" aria-hidden="true">{ICON[look]}</i>'


def e(x):
    return html.escape(str("" if x is None else x), quote=True)


def words(x, n):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(x or ""))).strip()[:n]


def iso(text):
    try:
        return datetime.strptime(str(text)[:10], "%Y-%m-%d").strftime("%b %-d, %Y")
    except ValueError:
        return str(text)


def day(text):
    """A short day for a narrow column."""
    return iso(text).split(",")[0]


def page(title, body, me=None, here="", version="", notice=None, trouble=None, wide=False):
    nav = "".join(f'<a href="{u}"{" aria-current=page" if here == u else ""}>{t}</a>' for u, t in (("/", "Found cars"), ("/connector", "Claude"))) if me else ""
    who = f'<p class="who">{e(me["name"])}</p>' if me else ""
    say = f'<p class="notice {notice[0]}" role="status">{e(notice[1])}</p>' if notice else ""
    say += f'<p class="notice bad" role="alert">{e(trouble)} The last good settings are in use until then.</p>' if trouble else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><meta name="theme-color" content="#111719"><style>{DARK}</style><title>{e(title)} | {SITE}</title><link rel="stylesheet" href="/static/style.css"><link rel="icon" href="/static/icon.svg"></head><body{" class=wide" if wide else ""}>
<header><a class="brand" href="/">{SITE}</a><nav>{nav}</nav>{who}</header><main>{say}{body}</main>
<footer><p>{SITE} {e(version)}. Not affiliated with, endorsed by or connected to Tesla or SC01 Check. What's here comes from ads and can be wrong, so check the car's own screen before you buy.</p></footer>
<script src="/static/app.js" defer></script></body></html>"""


def _checks(m):
    return '<ul class="checks">' + "".join(
        f'<li class="{LOOK[c["state"]]}">{icon(LOOK[c["state"]])}<span><b>{e(c["label"])}</b> <em class="sr">{SAY[LOOK[c["state"]]]}.</em> {e(c["text"])}</span></li>' for c in m["checks"]) + "</ul>"


def _call(ad):
    if ad.get("not_a_match"):
        return f'<p class="call skip">{icon("warn")} <b>Not a match</b> {e(ad.get("why"))}</p>'
    if not ad.get("call") and not ad.get("why"):
        return '<p class="call none"><b>Claude\'s call</b> None yet.</p>'
    skip = ad.get("call") == "skip it"
    return f'<p class="call {"skip" if skip else "go" if ad.get("call") else ""}">{icon("warn" if skip else "good") if ad.get("call") else ""} <b>Claude\'s call{": " + e(ad["call"]) if ad.get("call") else ""}</b> {e(ad.get("why") or "No reason given.")}</p>'


def _ad_facts(c):
    ad, hand = c["ad"], c["by_hand"]
    said = {True: "Yes", False: "No"}
    rows = [("price", "Price", f"${ad['price']:,}" if ad.get("price") is not None else None), ("miles", "Miles", f"{ad['miles']:,}" if ad.get("miles") is not None else None), ("location", "Location", ad.get("location") and _far(c)),
            ("trim", "Trim", ad.get("trim")), ("paint", "Paint", ad.get("paint")), ("interior", "Seats", ad.get("interior")), ("options", "Options", ad.get("options")), ("autopilot", "Autopilot", ad.get("autopilot")),
            ("free_supercharging", "Free Supercharging", said.get(ad.get("free_supercharging"))), ("fsd", "FSD bought", said.get(ad.get("fsd"))), ("premium_connectivity", "Premium Connectivity", said.get(ad.get("premium_connectivity"))),
            ("computer", "Autopilot computer", ad.get("computer")), ("mcu", "Touchscreen", ad.get("mcu")), ("screen_checked", "Software screen photo", {True: "Read", False: "None that can be read"}.get(ad.get("screen_checked"))),
            ("status", "Status", ad.get("status") and f"{STATUS[ad['status']][1]}{', checked ' + iso(ad['checked']) if ad.get('checked') else ''}"), ("title_status", "Title", ad.get("title_status")), ("accidents", "Accidents", ad.get("accidents")), ("marketplace", "Found on", ", ".join(dict.fromkeys(_market(a) + (f" (copied to {a['via']})" if a.get("via") else "") for a in reversed(ad.get("ads") or []))) or ad.get("marketplace")), ("seller", "Seller", ad.get("seller")), ("note", "Note", ad.get("note")),
            ("vin_from", "VIN read from", ad.get("vin_from")), ("found", "First found", ad.get("found") and iso(ad["found"])), ("seen", "Last seen", ad.get("seen") and iso(ad["seen"])),
            (None, "Prices", ", ".join(f"${p['price']:,} on {iso(p['day'])}" for p in c["prices"]) if len(c["prices"]) > 1 else None)]
    return "<dl>" + "".join(f"<div><dt>{e(t)}{' (set by you)' if k in hand else ''}</dt><dd>{e(v)}</dd></div>" for k, t, v in rows if v) + "</dl>"


def _market(a):
    """A name for the button: the marketplace as saved, or the site's own address."""
    name = str(a.get("marketplace") or "").strip()
    return name if name and name.lower() not in ("other", "dealer site", "dealer", "a dealer's site") else re.sub(r"^www\.", "", urllib.parse.urlsplit(a["link"]).hostname or "the ad")


def _links(ad):
    """One big button for each place the car was seen, newest first. Only http and https ever get here, and it's checked again."""
    ads = [a for a in reversed(ad.get("ads", [])) if re.match(r"https?://", str(a.get("link")), re.I)]
    return "".join(f'<a class="button{" open" if n else ""}" href="{e(a["link"])}" target="_blank" rel="noopener noreferrer nofollow">{"Ad" if n else "Real photos and ad"} on {e(_market(a))}</a>' for n, a in enumerate(ads[:3]))


def _far(c):
    far = f", {'about ' * c['miles_rough']}{c['miles_away']:,} mi away" if c["miles_away"] is not None else ", distance unknown"
    return c["ad"]["location"] + (far if c["home"] else "")


VIEWS = ("table", "cards")
# (key the column sorts by, heading, what it stands for, class). The facts that tell cars apart, the person's answer, then Claude's
COLUMNS = (("order", "#", "Best match", "n"), ("name", "Car", "", ""), (None, "VIN", "", ""), ("site", "Found on", "Every site it's listed on", "site"), ("price", "Price", "", "n"), ("miles", "Miles", "", "n"), ("away", "Location", "", "place"),
           ("paint", "Paint", "", "paint"), ("interior", "Seats", "", "seats"), ("mcu", "Screen", "Touchscreen computer", "mcu"), ("computer", "Computer", "Autopilot computer", "computer"), ("fsd", "FSD", "Full Self-Driving, bought", "yn"),
           ("sc", "Free SC", "Free Supercharging", "yn"), ("pc", "Conn.", "Premium Connectivity", "yn"), ("photo", "Photo", "Whether a photo of the car's software screen was read", "yn photo"), ("title", "Title", "Title status", "title"),
           ("status", "Status", "Whether it's still for sale, and the day that was checked", ""), ("call", "Recommendation", "", ""), ("answer", "You", "Your answer", ""), ("memo", "My notes", "Your own notes, apart from your answer", ""))
SORTS = (("order", "Best match"), ("price", "Price"), ("miles", "Miles"), ("away", "Distance"), ("added", "Newest"), ("call", "Recommendation"), ("answer", "Your answer"), ("name", "Car"), ("paint", "Paint"), ("interior", "Seats"),
         ("mcu", "Touchscreen"), ("computer", "Autopilot computer"), ("fsd", "FSD"), ("sc", "Free Supercharging"), ("pc", "Connectivity"), ("photo", "Screen photo"), ("title", "Title"), ("status", "Status"), ("site", "Found on"), ("memo", "My notes"))
ANSWERS = {"yes": "Interested", "no": "Not interested"}
WHY = (("price", "Price"), ("color", "Color"), ("miles", "Miles"), ("options", "Options"), ("location", "Location"), ("condition", "Condition"))
# Everything about a car that can be corrected: (field, label, kind)
EDITS = (("year", "Year", "num"), ("model", "Model", ("Model S", "Model X", "Model 3", "Model Y")), ("trim", "Trim", "text"), ("paint", "Paint", "text"), ("interior", "Seats", "text"), ("miles", "Miles", "num"), ("price", "Price", "num"),
         ("location", "Location", "text"), ("status", "Status", ("for sale", "sold", "gone")), ("mcu", "Touchscreen", ("MCU1", "MCU2", "MCU3")), ("computer", "Autopilot computer", ("HW1", "HW2", "HW2.5", "HW3", "HW4")), ("fsd", "FSD bought", "yn"), ("free_supercharging", "Free Supercharging", "yn"),
         ("premium_connectivity", "Premium Connectivity", "yn"), ("screen_checked", "Software screen photo read", "yn"), ("vin", "VIN", "text"), ("call", "Claude's call", ("look it up", "skip it")), ("not_a_match", "Not a match", "yn"),
         ("title_status", "Title", "text"), ("accidents", "Accidents", "text"), ("seller", "Seller", "text"), ("marketplace", "Found on", "text"), ("seen_on", "Copied to, if the link is a copy", "text"), ("link", "Ad link", "url"), ("found", "First found", "date"), ("seen", "Last seen", "date"),
         ("vin_from", "VIN read from", "text"), ("autopilot", "Autopilot, in the ad's words", "text"), ("options", "Options", "long"), ("note", "Note", "long"), ("why", "Reason for the call", "long"))
STATUS = {"for sale": ("good", "For sale"), "sold": ("warn", "Sold"), "gone": ("warn", "Listing gone"), None: ("unk", "Unknown")}
UP = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M2 7h2.6v6.5H2zM4.6 7.4L7.4 2c1.2 0 1.9.8 1.7 2l-.4 2.4h3.6c1 0 1.7.9 1.4 1.9l-1.2 4c-.2.7-.8 1.2-1.5 1.2H4.6"/></svg>'
DOWN = UP.replace("<path", '<path transform="matrix(1 0 0 -1 0 16)"')
PEN = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M2.5 13.5l.8-3.2 7.6-7.6 2.4 2.4-7.6 7.6zM9.4 4.2l2.4 2.4"/></svg>'


def _field(key, label, kind):
    pick = lambda xs: f'<select name="{key}"><option value="">Unknown</option>' + "".join(f'<option value="{v}">{t}</option>' for v, t in xs) + "</select>"
    if kind == "long":
        box = f'<textarea name="{key}" rows="2" maxlength="800"></textarea>'
    elif kind == "yn":
        box = pick((("yes", "Yes"), ("no", "No")))
    elif isinstance(kind, tuple):
        box = pick((x, x[:1].upper() + x[1:]) for x in kind)
    elif kind == "num":
        box = f'<input name="{key}" inputmode="numeric" maxlength="12" pattern="[$]?[0-9,. ]*k?" title="A number">'
    else:
        box = f'<input name="{key}" type="{kind}" maxlength="600">'
    return f'<label data-f="{key}"{" class=long" if kind == "long" else ""}><span>{label}</span>{box}</label>'


def _templates(me):
    """The forms for one car, here once. The page's script copies them into the car that's being answered or corrected."""
    csrf = f'<input type="hidden" name="csrf" value="{e(me["csrf"])}"><input type="hidden" name="car">'
    return f"""<template id="edit"><form method="post" action="/edit" class="edit" autocomplete="off">{csrf}<p class="hint">Empty means unknown. Claude leaves what you set alone.</p><div class="fields">{"".join(_field(*f) for f in EDITS)}</div>
<p class="act"><button name="do" value="save">Save</button><button type="button" class="plain" data-do="cancel">Cancel</button></p></form></template>
<template id="why"><form class="why">{csrf}<b></b><span class="chips">{"".join(f'<label><input type="checkbox" name="reasons" value="{k}">{t}</label>' for k, t in WHY)}</span><input name="words" maxlength="300" placeholder="Note" aria-label="Note"><button>Save</button><button type="button" class="plain" data-do="undo">Undo</button></form></template>
<template id="note"><form class="why note">{csrf}<label><b>My notes</b> <span class="hint">Only a note to yourself, not an answer.</span><textarea name="memo" rows="3" maxlength="2000"></textarea></label><button>Save</button><button type="button" class="plain" data-do="close">Cancel</button></form></template>"""


def found(me, cars, view="table", claude_in=False, **kw):
    """Every car. The ones answered with Not interested are here too, hidden until they're asked for."""
    trims = sorted({c["ad"]["trim"] for c in cars if c["ad"].get("trim")})
    markets = sorted({x for c in cars for a in c["ad"].get("ads") or [c["ad"]] for x in (a.get("marketplace"), a.get("via")) if x})
    opt = lambda xs: "".join(f'<option>{e(x)}</option>' for x in xs)
    tools = f"""<button type="button" class="narrow" id="more" aria-expanded="false" aria-controls="tools">Sort and filter</button>
<form class="tools" id="tools" autocomplete="off"><label>Sort <select name="sort">{"".join(f'<option value="{k}">{t}</option>' for k, t in SORTS)}</select></label>
<label>Your answer <select name="answer"><option value="">All but not interested</option><option value="open">Not answered yet</option><option value="yes">Interested</option><option value="no">Not interested</option><option value="all">All</option></select></label>
<label>Status <select name="status"><option value="">For sale</option><option value="over">Sold or gone</option><option value="all">All</option></select></label>
<label>Trim <select name="trim"><option value="">Any</option>{opt(trims)}</select></label>
<label>Max price <input name="price" inputmode="numeric" size="7"></label><label>Max miles <input name="miles" inputmode="numeric" size="7"></label>
<label>Found on <select name="market"><option value="">Anywhere</option>{opt(markets)}</select></label>
<label>Search <input name="find" type="search" maxlength="60"></label></form>""" if cars else ""
    if not cars:
        rows = f'<div class="empty">{draw.car(None, "big")}<h2>No cars yet</h2>' + ("<p>Claude is let in. The cars it finds show up here.</p>" if claude_in else '<p>Let Claude in, and the cars it finds show up here.</p><p><a class="button" href="/connector">Let Claude in</a></p>') + "</div>"
    elif view == "cards":
        rows = f'<div id="list">{"".join(_card(me, c) for c in cars)}</div>'
    else:
        head = "".join(f'<th scope="col"{f" class={chr(34)}{cls}{chr(34)}" if cls else ""}{f" title={chr(34)}{e(full)}{chr(34)}" if full else ""}{" aria-sort=ascending" if k == "order" else ""}>'
                       + (f'<button type="button" data-sort="{k}">{t}</button>' if k else t) + "</th>" for k, t, full, cls in COLUMNS)
        rows = f'<table id="list"><thead><tr>{head}</tr></thead>{"".join(_row(me, c, n) for n, c in enumerate(cars, 1))}</table>'
    far = f'<p class="hint">Distances are straight-line from {e(cars[0]["home"])}, so the drive is longer. One with a ~ goes by the state only.</p>' if cars and cars[0]["home"] else ""
    switch = '<p class="views" role="group" aria-label="View">' + "".join(f'<a href="/?view={v}"{" aria-current=true" if v == view else ""}>{v.title()}</a>' for v in VIEWS) + "</p>" if cars else ""
    return page("Found cars", f'<div class="head"><h1>Found cars</h1><output id="count"></output>{switch}</div>{tools}{rows}{far}{_templates(me) if cars else ""}{draw.SHAPES}', me, "/", wide=view != "cards", **kw)


CALLS = {"look it up": ("good", "Look it up", 0), "skip it": ("warn", "Skip it", 2)}


def _rec(ad):
    """Claude's recommendation in two or three words: (color, words, place when sorted)."""
    return ("warn", "Not a match", 3) if ad.get("not_a_match") else CALLS.get(ad.get("call"), ("unk", "No call yet", 1))


def _data(c):
    """What the page's script sorts, filters and fills the forms by."""
    ad, yn = c["ad"], lambda k: {True: 0, None: 1, False: 2}[c["ad"].get(k)]
    data = {"order": c["match"]["order"], "price": ad.get("price"), "miles": ad.get("miles"), "away": c["miles_away"], "added": -int(c["added"]), "call": _rec(ad)[2], "name": c["title"].lower(),
            "paint": str(ad.get("paint") or "").lower(), "interior": str(ad.get("interior") or "").lower(), "mcu": M.computer(ad.get("mcu")), "computer": M.computer(ad.get("computer")), "fsd": yn("fsd"), "sc": yn("free_supercharging"),
            "pc": yn("premium_connectivity"), "photo": yn("screen_checked"), "title": "" if not ad.get("title_status") else {"yes": 0, "no": 1}.get(_state(c, "title"), 1), "status": {"for sale": 0, None: 1, "sold": 2, "gone": 3}[ad.get("status")], "site": str(ad.get("marketplace") or "").lower(), "answer": {"yes": 0, None: 1, "no": 2}[c["answer"]], "trim": ad.get("trim"), "market": "|".join(x for a in ad.get("ads") or [ad] for x in (a.get("marketplace"), a.get("via")) if x),
            "text": " ".join(str(x) for x in (c["title"], c["vin"], ad.get("paint"), ad.get("interior"), ad.get("location"), ad.get("seller"), ad.get("options"), ad.get("note"), c["words"]) if x).lower(),
            "memo": c["memo"] or "", "car": json.dumps({"id": c["id"], "reasons": c["reasons"], "words": c["words"] or "", **{k: {True: "yes", False: "no", None: ""}.get(v, v) if not isinstance(v, int) or isinstance(v, bool) else v
                                                                                                 for k, v in ((f[0], c["vin"] if f[0] == "vin" else ad.get(f[0])) for f in EDITS)}}, ensure_ascii=False)}
    return " ".join(f'data-{k}="{e(v)}"' for k, v in data.items()) + (" hidden" if c["answer"] == "no" or ad.get("status") in ("sold", "gone") else "")


def _state(c, key):
    return next((x["state"] for x in c["match"]["checks"] if x["key"] == key), None)


def _drop(c):
    """The last price change, in words, or nothing."""
    p = [x["price"] for x in c["prices"][-2:]]
    return f'{"down" if p[1] < p[0] else "up"} ${abs(p[1] - p[0]):,}' if len(p) > 1 and p[0] != p[1] and p[1] == c["ad"].get("price") else ""


def verdict(c):
    """The person's answer in a line."""
    if not c["answer"]:
        return ""
    why = ", ".join(dict(WHY).get(x, x).lower() for x in c["reasons"])
    return ANSWERS[c["answer"]] + (f": {why}" if why else "") + "." + (f" {c['words']}" if c["words"] else "")


def _twins(me, c):
    """Cars this one could be, and the person's say in it."""
    out = ""
    for o in c["maybe"]:
        ad = o["ad"]
        facts = ", ".join(str(x) for x in (ad.get("paint"), f"{ad['miles']:,} miles" if ad.get("miles") is not None else None, ad.get("location"), ad.get("marketplace")) if x)
        one = "" if c["vin"] and o["vin"] else '<button name="do" value="same">It\'s the same car</button>'
        out += f"""<form method="post" action="/same" class="twin"><input type="hidden" name="csrf" value="{e(me["csrf"])}"><input type="hidden" name="car" value="{c["id"]}"><input type="hidden" name="other" value="{o["id"]}">
<span>{icon("unk")} <b>Maybe the same car as</b> <a href="#c{o["id"]}">{e(o["title"])}</a>{", " + e(facts) if facts else ""}.</span>{one}<button name="do" value="apart" class="plain">Not the same</button></form>"""
    return out


def _look(ad):
    return f"""<figure class="look"><div>{draw.car(ad.get("paint"), "big")}{draw.seats(ad.get("interior"))}</div><figcaption><b>Drawing, not a photo.</b> Paint: {e(ad.get("paint")) or "unknown"}. Seats: {e(ad.get("interior")) or "unknown"}.</figcaption></figure>"""


def _more(me, c):
    """Everything about a car, for both views."""
    ad, m = c["ad"], c["match"]
    wrong = f'<p class="differs">{icon("warn")} <b>This VIN can\'t be right.</b> {e(c["vin_problem"])} Check it against the ad.</p>' if c["vin_problem"] else ""
    check = "" if wrong or not c["vin"] else f'<a class="button open" href="{CHECK}" target="_blank" rel="noopener noreferrer">Open SC01 Check</a>'
    fit = f'<p class="fit">{icon(FIT[m["level"]])}<b>{e(m["headline"])}</b> <span>{m["counts"]["yes"]} good, {m["counts"]["no"] + m["counts"]["maybe"]} of concern, {m["counts"]["unknown"] + m["counts"]["claimed"]} unknown</span></p>'
    back = [k for k in c["by_hand"] if k not in ("vin", "link")]
    give = f'<form method="post" action="/edit" class="quiet"><input type="hidden" name="csrf" value="{e(me["csrf"])}"><input type="hidden" name="car" value="{c["id"]}"><button class="link" name="do" value="back">Undo my corrections</button></form>' if back else ""
    yours = f'<p class="yours">{e(verdict(c))}</p>'
    act = f'<p class="act">{_links(ad)}{check}<button type="button" class="plain" data-do="edit">Edit</button></p>'
    ad_ = ad.get("status_news")
    wrong += f'<p class="differs">{icon("warn")} You set this car to {STATUS[ad["status"]][1].lower()}. Since then an ad says {STATUS[ad_][1].lower()}, checked {e(iso(ad["checked"]))}. Edit the status if that\'s right.</p>' if ad_ else ""
    memo = f'<div class="mine"><h3>My notes</h3>{_memo(c)}</div>'
    return wrong + _twins(me, c), fit, yours + act + memo, give


def _copy(c):
    if not c["vin"]:
        return '<button type="button" class="add" data-do="edit" data-focus="vin">Add VIN</button>'
    return f'<button type="button" class="vin" data-copy="{e(c["vin"])}" title="Copy VIN" aria-label="Copy VIN {e(c["vin"])}"><span>{e(c["vin"])}</span></button>'


def _memo(c):
    """The person's note, or the way to write one. A click opens it to read whole and change."""
    return f'<button type="button" class="memo{"" if c["memo"] else " none"}" data-do="note" title="{e(c["memo"]) or "Add a note"}">{e(c["memo"]) or "Add note"}</button>'


def _answers(c):
    return '<span class="answers">' + "".join(f'<button type="button" class="{k}" data-answer="{k}" aria-pressed="{"true" if c["answer"] == k else "false"}" aria-label="{t}" title="{t}">{UP if k == "yes" else DOWN}</button>' for k, t in ANSWERS.items()) + "</span>"


def _sites(ad, no):
    """Every site a car is listed on, each a link to its ad there, the newest first. Two in the row, and the rest are counted."""
    ads, seen = [], set()
    for a in reversed(ad.get("ads") or []):
        if _market(a).lower() not in seen and re.match(r"https?://", str(a.get("link")), re.I):
            seen.add(_market(a).lower())
            ads.append(f'<a href="{e(a["link"])}" target="_blank" rel="noopener noreferrer nofollow"{f" title={chr(34)}Copied to {e(a["via"])}{chr(34)}" if a.get("via") else ""}{" class=past" if a.get("state") in ("sold", "gone") else ""}>{e(_market(a))}</a>')
    return ("".join(ads[:2 if len(ads) < 3 else 1]) + (f"<small>and {len(ads) - 1} more</small>" if len(ads) > 2 else "")) or e(ad.get("marketplace")) or no


def _yn(v):
    look, words, sign = {True: ("good", "Yes", ICON["good"]), False: ("warn", "No", CROSS)}.get(v, ("unk", "Unknown", "?"))
    return f'<span class="mark {look}" title="{words}"><span aria-hidden="true">{sign}</span><span class="sr">{words}</span></span>'


def _row(me, c, n):
    """One line for a car, and under it everything else, shut until the row is clicked."""
    ad, m = c["ad"], c["match"]
    look, words, _ = _rec(ad)
    wrong, fit, act, give = _more(me, c)
    drop = _drop(c)
    arrow = f' <span class="{"good" if drop.startswith("down") else "warn"}" title="{drop}"><span aria-hidden="true">{"↓" if drop.startswith("down") else "↑"}</span><span class="sr">{drop}</span></span>' if drop else ""
    away = f'<small>{"~" * c["miles_rough"]}{c["miles_away"]:,} mi away</small>' if c["home"] and c["miles_away"] is not None else ""
    no = '<span class="mark unk" title="Unknown"><span aria-hidden="true">?</span><span class="sr">Unknown</span></span>'
    mcu, hw = M.computer(ad.get("mcu")), M.computer(ad.get("computer"))
    cell = lambda f, cls, inner, title="": f'<td class="{cls}" data-cell="{f}"{f" title={chr(34)}{e(title)}{chr(34)}" if title else ""}>{inner}</td>'
    stand = STATUS[ad.get("status")]
    status = f'<span class="{stand[0]}">{stand[1]}</span>' + (f'<small>{day(ad["checked"])}</small>' if ad.get("checked") else "") + ('<span class="maybe">Check</span>' if ad.get("status_news") else "")
    title = f'<span class="{LOOK.get(_state(c, "title"), "unk")}">{e(ad["title_status"][:1].upper() + ad["title_status"][1:])}</span>' if ad.get("title_status") else no
    twin = '<span class="maybe">Same car?</span>' if c["maybe"] else ""
    return f"""<tbody class="car {m['level']}{" over" if ad.get("status") in ("sold", "gone") else ""}" id="c{c["id"]}" {_data(c)}><tr class="row"><td class="n rank">{n}</td><th scope="row" class="name" data-cell="year model trim">{draw.car(ad.get("paint"))}<button type="button" class="expand" aria-expanded="false" aria-controls="d{c["id"]}">{e(c["title"])}</button>{twin}</th>
{cell("vin", "id wrong" if c["vin_problem"] else "id", _copy(c))}{cell("marketplace", "site", _sites(ad, no), ", ".join(dict.fromkeys(_market(a) for a in reversed(ad.get("ads") or []))))}
{cell("price", "n price", f"${ad['price']:,}{arrow}" if ad.get("price") is not None else no)}{cell("miles", "n miles", f"{ad['miles']:,}<span class=unit> mi</span>" if ad.get("miles") is not None else no)}{cell("location", "place", (e(ad.get("location")) or no) + away, ad.get("location"))}
{cell("paint", "paint", e(ad.get("paint")) or no, ad.get("paint"))}{cell("interior", "seats", e(ad.get("interior")) or no, ad.get("interior"))}{cell("mcu", "mcu", f"MCU{mcu}" if mcu else no, ad.get("mcu"))}{cell("computer", "computer", f"{'AP' if float(hw) < 3 else 'HW'}{hw}" if hw else no, ad.get("computer"))}
{cell("fsd", "yn", _yn(ad.get("fsd")))}{cell("free_supercharging", "yn", _yn(ad.get("free_supercharging")))}{cell("premium_connectivity", "yn", _yn(ad.get("premium_connectivity")))}{cell("screen_checked", "yn photo", _yn(ad.get("screen_checked")))}
{cell("title_status", "title", title, ad.get("title_status"))}{cell("status", "status", status, f"Last checked {iso(ad['checked'])}" if ad.get("checked") else "")}{cell("call", "rec", f'<span class="{look}">{words}</span>')}<td class="you">{_answers(c)}<button type="button" class="pen" data-do="edit" aria-label="Edit this car" title="Edit this car">{PEN}</button></td><td class="notes">{_memo(c)}</td></tr>
<tr class="detail" id="d{c["id"]}" hidden><td colspan="{len(COLUMNS)}"><div class="more">{wrong}<div class="first">{_look(ad)}<div>{_call(ad)}{act}</div></div><div class="two"><div><h3>How it measures up</h3>{fit}{_checks(m)}</div><div><h3>What the ad says</h3>{_ad_facts(c)}</div></div>{give}</div></td></tr></tbody>"""


def _card(me, c):
    ad, m = c["ad"], c["match"]
    price = f"${ad['price']:,}" if ad.get("price") is not None else "Price unknown"
    miles = f"{ad['miles']:,} miles" if ad.get("miles") is not None else "Miles unknown"
    wrong, fit, act, give = _more(me, c)
    return f"""<article class="car {m['level']}" id="c{c["id"]}" {_data(c)}>
<div class="top">{draw.car(ad.get("paint"))}<h2>{e(c["title"])}</h2><p class="price">{price}<small>{_drop(c)}</small></p></div>
<p class="meta">{STATUS[ad.get("status")][1] + " · " if ad.get("status") else ""}{miles} · {e(_far(c)) if ad.get("location") else "Location unknown"}{" · " + e(ad["marketplace"]) if ad.get("marketplace") else ""}</p>
<div class="vinrow">{_copy(c)}{_answers(c)}</div><div class="more">{wrong}{_look(ad)}
{fit}{_call(ad)}{act}<details><summary>How it measures up</summary>{_checks(m)}</details><details><summary>What the ad says</summary>{_ad_facts(c)}</details>{give}</div></article>"""


def claude(me, connector, **kw):
    """Letting Claude in, changing its key and shutting it out."""
    hid = f'<input type="hidden" name="csrf" value="{e(me["csrf"])}">'
    if connector.get("person") == me["id"]:
        state = f"On since {iso(connector['seen'])}, and only for the key it first saw." if connector.get("key") else "On, and waiting for Claude's first connection."
        body = f'<p>{icon("good" if connector.get("key") else "unk")} {e(state)}</p><form method="post" action="/connector" class="row">{hid}<button name="do" value="renew">I changed the key</button><button name="do" value="off">Turn it off</button></form>'
    elif connector.get("person"):
        body = "<p>It's in use by someone else on this site.</p>"
    else:
        body = f'<p>Off. Turning it on lets Claude save the cars it finds and read the list, and keep what you\'re looking for, which ranks the cars.</p><form method="post" action="/connector" class="row">{hid}<button name="do" value="on">Let Claude in</button></form>'
    return page("Claude", f'<div class="head"><h1>Claude</h1></div><section><h2>Connector</h2>{body}</section>', me, "/connector", **kw)
