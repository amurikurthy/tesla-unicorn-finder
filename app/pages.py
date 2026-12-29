"""The web pages. Everything from outside goes through e()."""
import html
import re
import urllib.parse
from datetime import datetime

SITE = "Tesla Unicorn Finder"
DARK = "html{background:#111719;color:#dce3e1;color-scheme:dark}"   # in the page itself, so nothing light shows while the stylesheet loads
_SVG = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">{}</svg>'
ICON = {"good": _SVG.format('<path d="M3 8.5l3.2 3.2L13 4.8"/>'), "warn": _SVG.format('<path d="M8 2.2L14.4 13.4H1.6zM8 6.6v2.8M8 11.6v.01" stroke-width="1.7"/>'), "unk": "?"}
# Three colors everywhere: green is good, orange is a concern, gray is unknown.
LOOK = {"yes": "good", "no": "warn", "maybe": "warn", "unknown": "unk", "claimed": "unk"}
SAY = {"good": "Good", "warn": "Concern", "unk": "Unknown"}
FIT = {"good": "good", "near": "warn", "no": "warn"}
CHECK = "https://sc01check.com/"      # where the person takes a VIN themselves. This site never calls it


def icon(look):
    return f'<i class="{look}" aria-hidden="true">{ICON[look]}</i>'


def e(x):
    return html.escape(str("" if x is None else x), quote=True)


def iso(text):
    try:
        return datetime.strptime(str(text)[:10], "%Y-%m-%d").strftime("%b %-d, %Y")
    except ValueError:
        return str(text)


def page(title, body, me=None, here="", version="", notice=None, trouble=None):
    nav = "".join(f'<a href="{u}"{" aria-current=page" if here == u else ""}>{t}</a>' for u, t in (("/", "Found cars"), ("/preferences", "Preferences"), ("/connector", "Claude"))) if me else ""
    who = f'<p class="who">{e(me["name"])}</p>' if me else ""
    say = f'<p class="notice {notice[0]}" role="status">{e(notice[1])}</p>' if notice else ""
    say += f'<p class="notice bad" role="alert">{e(trouble)} The last good settings are in use until then.</p>' if trouble else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><meta name="theme-color" content="#111719"><style>{DARK}</style><title>{e(title)} | {SITE}</title><link rel="stylesheet" href="/static/style.css"><link rel="icon" href="/static/icon.svg"></head><body>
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
    return f'<p class="call {"skip" if skip else "go"}">{icon("warn" if skip else "good") if ad.get("call") else ""} <b>Claude\'s call{": " + e(ad["call"]) if ad.get("call") else ""}</b> {e(ad.get("why") or "No reason given.")}</p>'


def _ad_facts(c):
    ad = c["ad"]
    said = {True: "Yes", False: "No"}
    rows = [("Trim", ad.get("trim")), ("Paint", ad.get("paint")), ("Interior", ad.get("interior")), ("Options", ad.get("options")), ("Autopilot", ad.get("autopilot")),
            ("Free Supercharging", said.get(ad.get("free_supercharging"))), ("FSD bought", said.get(ad.get("fsd"))), ("Premium Connectivity", said.get(ad.get("premium_connectivity"))),
            ("Autopilot computer", ad.get("computer")), ("Touchscreen", ad.get("mcu")), ("Title", ad.get("title_status")), ("Accidents", ad.get("accidents")), ("Seller", ad.get("seller")), ("Note", ad.get("note")),
            ("VIN read from", ad.get("vin_from")), ("First found", iso(ad.get("found"))), ("Last seen", iso(ad.get("seen"))),
            ("Prices", ", ".join(f"${p['price']:,} on {iso(p['day'])}" for p in c["prices"]) if len(c["prices"]) > 1 else None)]
    return "<dl>" + "".join(f"<div><dt>{e(k)}</dt><dd>{e(v)}</dd></div>" for k, v in rows if v) + "</dl>"


def _market(a):
    """A name for the button: the marketplace as saved, or the site's own address."""
    name = str(a.get("marketplace") or "").strip()
    return name if name and name.lower() not in ("other", "dealer site", "dealer", "a dealer's site") else re.sub(r"^www\.", "", urllib.parse.urlsplit(a["link"]).hostname or "the ad")


def _links(ad):
    """One big button for each place the car was seen, newest first. Only http and https ever get here, and it's checked again."""
    ads = [a for a in reversed(ad.get("ads", [])) if re.match(r"https?://", str(a.get("link")), re.I)]
    return "".join(f'<a class="button open" href="{e(a["link"])}" target="_blank" rel="noopener noreferrer nofollow">Open on {e(_market(a))}</a>' for a in ads[:3])


def _place(c):
    ad = c["ad"]
    if not ad.get("location"):
        return "Location unknown"
    far = f", {c['miles_away']:,} mi away" if c["miles_away"] is not None else ", distance unknown"
    return e(ad["location"]) + (far if c["home"] else "")


def found(me, cars, dismissed, ask=False, **kw):
    trims = sorted({c["ad"]["trim"] for c in cars if c["ad"].get("trim")})
    markets = sorted({a.get("marketplace") for c in cars for a in c["ad"].get("ads", [c["ad"]]) if a.get("marketplace")})
    opt = lambda xs: "".join(f'<option>{e(x)}</option>' for x in xs)
    tools = f"""<form class="tools" id="tools"><label>Sort <select name="sort"><option value="order">Best match</option><option value="price">Price</option><option value="miles">Miles</option>
<option value="away">Distance</option><option value="added">Newest</option></select></label><label>Trim <select name="trim"><option value="">Any</option>{opt(trims)}</select></label>
<label>Max price <input name="price" inputmode="numeric" size="7"></label><label>Max miles <input name="miles" inputmode="numeric" size="7"></label>
<label>Found on <select name="market"><option value="">Anywhere</option>{opt(markets)}</select></label>
<label>Search <input name="find" type="search" maxlength="60"></label><output id="count"></output></form>""" if cars else ""
    rows = "".join(_found_row(me, c) for c in cars) or (
        '<div class="empty"><h2>No cars here yet</h2><p>Claude saves the cars it finds here, once you <a href="/connector">let it in</a>.</p></div>' if not dismissed else '<div class="empty"><h2>Nothing dismissed</h2></div>')
    far = '<p class="hint">Distances are straight-line from ' + e(cars[0]["home"]) + ", so the drive is longer.</p>" if cars and cars[0]["home"] else ""
    other = '<a href="/">Back to found cars</a>' if dismissed else '<a href="/?dismissed=1">Dismissed cars</a>'
    tell = '<section class="ask"><h2>What are you looking for?</h2><p>Set your town, trims, price and must-haves, and cars are ranked for you.</p><a class="button" href="/preferences">Set your preferences</a></section>' if ask and not dismissed else ""
    return page("Dismissed cars" if dismissed else "Found cars", f'{tell}<div class="head"><h1>{"Dismissed cars" if dismissed else "Found cars"}</h1>{other}</div>{tools}{far}<div id="list">{rows}</div>', me, "/", **kw)


def _found_row(me, c):
    ad, m = c["ad"], c["match"]
    price = f"${ad['price']:,}" if ad.get("price") is not None else "Price unknown"
    drop = ""
    if len(c["prices"]) > 1 and c["prices"][-1]["price"] != c["prices"][-2]["price"]:
        diff = c["prices"][-1]["price"] - c["prices"][-2]["price"]
        drop = f'<small>{"down" if diff < 0 else "up"} ${abs(diff):,}</small>'
    miles = f"{ad['miles']:,} miles" if ad.get("miles") is not None else "Miles unknown"
    data = {"order": m["order"], "price": ad.get("price", ""), "miles": ad.get("miles", ""), "away": "" if c["miles_away"] is None else c["miles_away"], "added": -int(c["added"]),
            "trim": ad.get("trim", ""), "market": "|".join(a.get("marketplace") or "" for a in ad.get("ads", [ad])),
            "text": " ".join(str(x) for x in (c["title"], c["vin"], ad.get("paint"), ad.get("interior"), ad.get("location"), ad.get("seller")) if x).lower()}
    wrong = f'<p class="differs">{icon("warn")} <b>This VIN can\'t be right.</b> {e(c["vin_problem"])} Check it against the ad.</p>' if c["vin_problem"] else ""
    check = "" if wrong else f'<a class="button open" href="{CHECK}" target="_blank" rel="noopener noreferrer">Open SC01 Check</a>'
    hide = f'<form method="post" action="/dismiss" class="quiet"><input type="hidden" name="csrf" value="{e(me["csrf"])}"><input type="hidden" name="vin" value="{e(c["vin"])}"><input type="hidden" name="on" value="{0 if c["dismissed"] else 1}"><button class="link">{"Bring back" if c["dismissed"] else "Dismiss"}</button></form>'
    return f"""<article class="car {m['level']}" {" ".join(f'data-{k}="{e(v)}"' for k, v in data.items())}>
<div class="top"><h2>{e(c["title"])}</h2><p class="price">{price}{drop}</p></div>
<p class="meta">{miles} · {_place(c)}{" · " + e(ad["marketplace"]) if ad.get("marketplace") else ""}</p>
<div class="vinrow"><span class="vin" id="v{e(c["vin"])}">{e(c["vin"])}</span><button type="button" data-copy="v{e(c["vin"])}">Copy VIN</button></div>{wrong}
<p class="fit">{icon(FIT[m["level"]])}<b>{e(m["headline"])}</b> <span>{m["counts"]["yes"]} good, {m["counts"]["no"] + m["counts"]["maybe"]} of concern, {m["counts"]["unknown"] + m["counts"]["claimed"]} unknown</span></p>
{_call(ad)}<p class="act">{check}{_links(ad)}</p><details><summary>How it measures up</summary>{_checks(m)}</details><details><summary>What the ad says</summary>{_ad_facts(c)}</details>{hide}</article>"""


def claude(me, connector, **kw):
    """Letting Claude in, changing its key and shutting it out."""
    hid = f'<input type="hidden" name="csrf" value="{e(me["csrf"])}">'
    if connector.get("person") == me["id"]:
        state = f"On since {iso(connector['seen'])}, and only for the key it first saw." if connector.get("key") else "On, and waiting for Claude's first connection."
        body = f'<p>{icon("good" if connector.get("key") else "unk")} {e(state)}</p><form method="post" action="/connector" class="row">{hid}<button name="do" value="renew">I changed the key</button><button name="do" value="off">Turn it off</button></form>'
    elif connector.get("person"):
        body = "<p>It's in use by someone else on this site.</p>"
    else:
        body = f'<p>Off. Turning it on lets Claude save the cars it finds and read the list, ranked by your preferences.</p><form method="post" action="/connector" class="row">{hid}<button name="do" value="on">Let Claude in</button></form>'
    return page("Claude", f'<div class="head"><h1>Claude</h1></div><section><h2>Connector</h2>{body}</section>', me, "/connector", **kw)


def _chips(key, want):
    import wants
    now = [str(x) for x in want.get(key) or []]
    return '<div class="chips">' + "".join(f'<label><input type="checkbox" name="{key}" value="{e(x)}"{" checked" if x in now else ""}> {e(x[:1].upper() + x[1:])}</label>' for x in wants.choices(key, now)) + "</div>"


def _group(title, hint, body):
    return f'<fieldset><legend>{title}</legend>{f"<p class=hint>{hint}</p>" if hint else ""}{body}</fieldset>'


def preferences(me, want, source, **kw):
    import wants
    tick = lambda k, t: f'<label><input type="checkbox" name="{k}" value="1"{" checked" if want.get(k) else ""}> {t}</label>'
    num = lambda k, t, sign="": f'<label>{t} <span class="money">{sign}<input name="{k}" inputmode="numeric" maxlength="12" value="{e(want.get(k) or "")}"></span></label>'
    low = wants.oldest(want.get("computers"))
    comp = "".join(f'<option value="{v}"{" selected" if v == low else ""}>{t}</option>' for v, t in wants.COMPUTERS)
    top = any(want.get(k) for k in ("price_top_car", "top_car_miles", "top_car_trims"))
    intro = {"none": "Nothing is set yet. Fill in what matters to you and leave the rest.", "file": "This list comes from the site's config file. Save it to make it your own.",
             "own": "Only your own view is ranked by this list. Everyone else has theirs."}.get(source, "")
    body = f"""<div class="head"><h1>Preferences</h1></div>{f'<p class="hint">{intro}</p>' if intro else ""}
<form method="post" action="/preferences" class="prefs" autocomplete="off"><input type="hidden" name="csrf" value="{e(me["csrf"])}">
<section><h2>Must-haves</h2>{_group("Perks", "A car without one of these isn't a match.", '<div class="chips wide">' + "".join(tick(k, t) for k, t in wants.MUSTS) + "</div>")}
<label class="field">Oldest Autopilot computer you'd take <select name="computer">{comp}</select><small>Newer ones always count.</small></label></section>
<section><h2>The car</h2>{_group("Models", "Leave any row empty to take them all.", _chips("models", want))}{_group("Model years", "", _chips("years", want))}
{_group("Battery trims, Model S and X", "", _chips("trims", want))}<div class="chips wide">{tick("performance_cars", "Performance cars are fine, like a P90D")}</div></section>
<section><h2>Price</h2><div class="row">{num("price", "Under", "$")}</div><details{" open" if top else ""}><summary>Pay more for a low-mileage top trim</summary>
<div class="row">{num("price_top_car", "Up to", "$")}{num("top_car_miles", "With at most this many miles")}</div>{_group("For these trims", "", _chips("top_car_trims", want))}</details></section>
<section><h2>Colors</h2>{_group("Paint you want", "Leave both paint rows empty to take any color.", _chips("paint", want))}{_group("Paint you'd take at the right price", "", _chips("paint_maybe", want))}{_group("Seats", "", _chips("seats", want))}</section>
<section><h2>Location</h2><label class="field">Your town <input name="home" maxlength="80" value="{e(want.get("home"))}" placeholder="Springfield, IL"><small>For the distance to each car.</small></label>
<label class="field">States to leave out <input name="states_out" maxlength="80" value="{e(", ".join(map(str, want.get("states_out") or [])))}" placeholder="AK, HI"></label></section>
<p class="save"><button>Save preferences</button></p></form>"""
    return page("Preferences", body, me, "/preferences", **kw)
