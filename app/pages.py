"""The web pages. Everything from outside goes through e()."""
import html
import re
import urllib.parse
from datetime import datetime

SITE = "Tesla Unicorn Finder"
DARK = "html{background:#111719;color:#dce3e1;color-scheme:dark}"   # in the page itself, so nothing light shows while the stylesheet loads
_SVG = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">{}</svg>'
ICON = {"good": _SVG.format('<path d="M3 8.5l3.2 3.2L13 4.8"/>'), "warn": _SVG.format('<path d="M8 2.2L14.4 13.4H1.6zM8 6.6v2.8M8 11.6v.01" stroke-width="1.7"/>'), "unk": "?", "plain": "i"}
# Three colors everywhere: green is good, orange is a concern, gray is unknown. Plain facts get none.
LOOK = {"yes": "good", "no": "warn", "maybe": "warn", "unknown": "unk", "claimed": "unk", "info": "plain"}
SAY = {"good": "Good", "warn": "Concern", "unk": "Unknown", "plain": ""}
FIT = {"checks-out": "good", "good": "good", "open": "unk", "near": "warn", "no": "warn"}


def icon(look):
    return f'<i class="{look}" aria-hidden="true">{ICON[look]}</i>'


def e(x):
    return html.escape(str("" if x is None else x), quote=True)


def day(ts):
    return datetime.fromtimestamp(ts).strftime("%b %-d, %Y")


def iso(text):
    try:
        return datetime.strptime(str(text)[:10], "%Y-%m-%d").strftime("%b %-d, %Y")
    except ValueError:
        return str(text)


def usd(cents):
    return f"${cents / 100:,.2f}"


def page(title, body, me=None, here="", version="", notice=None, trouble=None):
    nav = "".join(f'<a href="{u}"{" aria-current=page" if here == u else ""}>{t}</a>' for u, t in (("/", "Found cars"), ("/cars", "Looked up"), ("/preferences", "Preferences"), ("/accounts", "Accounts"))) if me else ""
    who = ""
    if me:
        left = " · ".join(f"{e(a['name'])} {usd(a['left_cents'])}" for a in me["accounts"]) or "no Tesla account yet"
        who = f'<p class="who">{e(me["name"])} <span>{left}</span></p>'
    say = f'<p class="notice {notice[0]}" role="status">{e(notice[1])}</p>' if notice else ""
    say += f'<p class="notice bad" role="alert">{e(trouble)} The last good settings are in use until then.</p>' if trouble else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><meta name="theme-color" content="#111719"><style>{DARK}</style><title>{e(title)} | {SITE}</title><link rel="stylesheet" href="/static/style.css"><link rel="icon" href="/static/icon.svg"></head><body>
<header><a class="brand" href="/">{SITE}</a><nav>{nav}</nav>{who}</header><main>{say}{body}</main>
<footer><p>{SITE} {e(version)}. Not affiliated with, endorsed by or connected to Tesla. Records come from Tesla through each person's own account, and can change or be wrong: check the car's own screen before you buy.</p></footer>
<script src="/static/app.js" defer></script></body></html>"""


def vin_box(value="", focus=True):
    return f"""<form class="vinbox" method="get" action="/car"><label for="vin">Check a VIN</label>
<div><input id="vin" name="vin" value="{e(value)}" maxlength="24" autocomplete="off" autocapitalize="characters" spellcheck="false" placeholder="17 characters" required{" autofocus" if focus else ""}><button>Open</button></div>
<p>Opening a VIN is free. Tesla is only asked when you say so.</p></form>"""


def _accounts(me):
    opts, first = "", True
    for a in me["accounts"]:
        out = a["lookups_left"] < 1
        opts += (f'<label class="pick{" off" if out else ""}"><input type="radio" name="account" value="{e(a["id"])}" required{" disabled" if out else ""}'
                 f'{" checked" if first and not out and len(me["accounts"]) == 1 else ""}><span>{e(a["name"])}</span>'
                 f'<b>{usd(a["left_cents"])} left</b><small>{"stopped for this month" if out else str(a["lookups_left"]) + " lookups before the stop"}</small></label>')
    return f"<fieldset><legend>Which account pays?</legend>{opts}</fieldset>"


def picker(me, vin, fresh=False):
    """The account picker behind every paid lookup."""
    if not me["accounts"]:
        return '<p class="hint">To pull Tesla\'s record, first <a href="/accounts">add your own Tesla app</a>.</p>'
    form = f"""<form method="post" action="/lookup" class="picker"><input type="hidden" name="csrf" value="{e(me['csrf'])}"><input type="hidden" name="vin" value="{e(vin)}">
{'<input type="hidden" name="fresh" value="1">' if fresh else ''}{_accounts(me)}<button>{"Pull it again" if fresh else "Look it up"} for $0.10</button></form>"""
    return f'<details class="look"><summary>{"Pull fresh data" if fresh else "Look it up with Tesla"}</summary>{form}</details>'


def _checks(m):
    return '<ul class="checks">' + "".join(
        f'<li class="{LOOK[c["state"]]}">{icon(LOOK[c["state"]])}<span><b>{e(c["label"])}</b> <em class="sr">{SAY[LOOK[c["state"]]]}.</em> {e(c["text"])}</span></li>' for c in m["checks"]) + "</ul>"


def _notes(notes):
    return "".join(f'<p class="{n["kind"]}">{icon("good") + " <b>The ad missed this.</b> " if n["kind"] == "find" else icon("warn") + " "}{e(n["text"])}</p>' for n in notes)


def _call(ad):
    if ad.get("not_a_match"):
        return f'<p class="call skip">{icon("warn")} <b>Not a match</b> {e(ad.get("why"))}</p>'
    if not ad.get("call") and not ad.get("why"):
        return '<p class="call none"><b>Claude\'s call</b> None yet.</p>'
    skip = ad.get("call") == "skip it"
    return f'<p class="call {"skip" if skip else "go"}">{icon("warn" if skip else "good") if ad.get("call") else ""} <b>Claude\'s call{": " + e(ad["call"]) if ad.get("call") else ""}</b> {e(ad.get("why") or "No reason given.")}</p>'


def _ad_facts(c, dl=True):
    ad = c["ad"]
    said = {True: "Yes", False: "No"}
    rows = [("Trim", ad.get("trim")), ("Paint", ad.get("paint")), ("Interior", ad.get("interior")), ("Options", ad.get("options")), ("Autopilot", ad.get("autopilot")),
            ("Free Supercharging", said.get(ad.get("free_supercharging"))), ("FSD bought", said.get(ad.get("fsd"))), ("Premium Connectivity", said.get(ad.get("premium_connectivity"))),
            ("Autopilot computer", ad.get("computer")), ("Touchscreen", ad.get("mcu")), ("Title", ad.get("title_status")), ("Accidents", ad.get("accidents")), ("Seller", ad.get("seller")), ("Note", ad.get("note")),
            ("VIN read from", ad.get("vin_from")), ("First found", iso(ad.get("found"))), ("Last seen", iso(ad.get("seen"))),
            ("Prices", ", ".join(f"${p['price']:,} on {iso(p['day'])}" for p in c["prices"]) if len(c["prices"]) > 1 else None)]
    return "<dl>" + "".join(f"<div><dt>{e(k)}</dt><dd>{e(v)}</dd></div>" for k, v in rows if v) + "</dl>"


def _code(c):
    return f" <code>{e(c)}</code>" if c else ""


def _price(n):
    return f"${n:,.0f}" if n else "Included" if n == 0 else ""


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
<label>Tesla's record <select name="pulled"><option value="">Any</option><option value="0">Not pulled</option><option value="1">Pulled</option></select></label><output id="count"></output></form>""" if cars else ""
    rows = "".join(_found_row(me, c) for c in cars) or (
        '<div class="empty"><h2>No cars here yet</h2><p>Claude can save cars it finds in ads here. Until then, open any VIN above.</p></div>' if not dismissed else '<div class="empty"><h2>Nothing dismissed</h2></div>')
    far = '<p class="hint">Distances are straight-line from ' + e(cars[0]["home"]) + ", so the drive is longer.</p>" if cars and cars[0]["home"] else ""
    other = '<a href="/">Back to found cars</a>' if dismissed else '<a href="/?dismissed=1">Dismissed cars</a>'
    tell = '<section class="ask"><h2>What are you looking for?</h2><p>Set your town, trims, price and must-haves, and cars are ranked for you.</p><a class="button" href="/preferences">Set your preferences</a></section>' if ask and not dismissed else ""
    return page("Dismissed cars" if dismissed else "Found cars", f'{tell}{"" if dismissed else vin_box(focus=False)}<div class="head"><h1>{"Dismissed cars" if dismissed else "Found cars"}</h1>{other}</div>{tools}{far}<div id="list">{rows}</div>', me, "/", **kw)


def _found_row(me, c):
    ad, m = c["ad"], c["match"]
    price = f"${ad['price']:,}" if ad.get("price") is not None else "Price unknown"
    drop = ""
    if len(c["prices"]) > 1 and c["prices"][-1]["price"] != c["prices"][-2]["price"]:
        diff = c["prices"][-1]["price"] - c["prices"][-2]["price"]
        drop = f'<small>{"down" if diff < 0 else "up"} ${abs(diff):,}</small>'
    miles = f"{ad['miles']:,} miles" if ad.get("miles") is not None else "Miles unknown"
    data = {"order": m["order"], "price": ad.get("price", ""), "miles": ad.get("miles", ""), "away": "" if c["miles_away"] is None else c["miles_away"], "added": -int(c["added"]),
            "trim": ad.get("trim", ""), "market": "|".join(a.get("marketplace") or "" for a in ad.get("ads", [ad])), "pulled": int(bool(c["result"]))}
    if c["vin_problem"]:
        act = f'<p class="differs">{icon("warn")} <b>This VIN can\'t be right.</b> {e(c["vin_problem"])} Check it against the ad.</p><p class="act">{_links(ad)}</p>'
    elif c["result"]:
        act = f'{_notes(c["notes"])}<p class="act"><a class="button" href="/car/{e(c["vin"])}">Open Tesla\'s record</a>{_links(ad)}</p>'
    else:
        act = f'<div class="act">{picker(me, c["vin"])}{_links(ad)}</div>'
    hide = f'<form method="post" action="/dismiss" class="quiet"><input type="hidden" name="csrf" value="{e(me["csrf"])}"><input type="hidden" name="vin" value="{e(c["vin"])}"><input type="hidden" name="on" value="{0 if c["dismissed"] else 1}"><button class="link">{"Bring back" if c["dismissed"] else "Dismiss"}</button></form>'
    name = f'<a href="/car/{e(c["vin"])}">{e(c["title"])}</a>' if not c["vin_problem"] else e(c["title"])
    return f"""<article class="car {m['level']}" {" ".join(f'data-{k}="{e(v)}"' for k, v in data.items())}>
<div class="top"><div><h2>{name}</h2><p class="vin">{e(c["vin"])}</p></div><p class="price">{price}{drop}</p></div>
<p class="meta">{miles} · {_place(c)}{" · " + e(ad["marketplace"]) if ad.get("marketplace") else ""}</p>
<p class="fit">{icon(FIT[m["level"]])}<b>{e(m["headline"])}</b> <span>{m["counts"]["yes"]} good, {m["counts"]["no"] + m["counts"]["maybe"]} of concern, {m["counts"]["unknown"] + m["counts"]["claimed"]} unknown</span></p>
{_call(ad)}{act}<details><summary>How it measures up</summary>{_checks(m)}</details><details><summary>What the ad says</summary>{_ad_facts(c)}</details>{hide}</article>"""


def looked_up(me, cars, want, **kw):
    cell = lambda k, v: f'<td>{icon(tone(k, v, want)) if tone(k, v, want) != "plain" else ""}{e(v["answer"])}</td>'
    rows = "".join(f'<tr data-text="{e((c["title"] + " " + c["vin"] + " " + str(c["paint"])).lower())}"><th scope="row"><a href="/car/{e(c["vin"])}">{e(c["title"])}</a><span class="vin">{e(c["vin"])}</span><small>{e(c["paint"] or "")}</small></th>'
                   f'{cell("supercharging", c["supercharging"])}{cell("fsd", c["fsd"])}{cell("connectivity", c["connectivity"])}{cell("computer", c["computer"])}<td>{day(c["looked_up"])}<small>{e(c["by"])}</small></td></tr>' for c in cars)
    body = f"""{vin_box(focus=False)}<div class="head"><h1>Looked up</h1></div><p class="hint">Everyone's lookups land here, and opening one again is free.</p>""" + (
        f"""<label class="search">Find <input id="search" type="search" placeholder="VIN, trim or paint"></label><div class="scroll"><table id="cars"><thead><tr><th>Car</th><th>Free Supercharging</th><th>FSD bought</th><th>Premium Connectivity</th><th>Computer</th><th>Looked up</th></tr></thead><tbody>{rows}</tbody></table></div>"""
        if cars else '<div class="empty"><h2>Nothing looked up yet</h2><p>The first car anyone pulls from Tesla shows up here.</p></div>')
    return page("Looked up", body, me, "/cars", **kw)


def tone(key, v, want):
    """Good, a concern, unknown or plain, by the want list. What nobody asked for is never a concern."""
    if key == "computer":
        import match
        got, ok = match.computer(v["answer"]) if v["status"] == "info" else None, [match.computer(x) for x in want.get("computers") or []]
        return "unk" if not got and ok else "plain" if not ok or not got else "good" if got in ok or float(got) > max(map(float, ok)) else "warn"
    wanted = want.get({"supercharging": "free_supercharging", "fsd": "fsd_bought", "connectivity": "premium_connectivity"}[key])
    return {"yes": "good", "unknown": "unk"}.get(v["status"], "warn" if wanted else "plain")


def code_tone(code, want):
    """Only the option codes that change what the car is worth to someone get a color."""
    if code in ("SC01", "APPF", "APF2", "CPF1"):
        return "good"
    if code in ("SC00", "SC04", "SC05", "SC06") and want.get("free_supercharging") or code == "CPF0" and want.get("premium_connectivity") or code in ("BR03", "BR05"):
        return "warn"
    if code in ("APH1", "APH2", "APH3", "APH4", "AP04"):
        t = tone("computer", {"status": "info", "answer": {"APH1": "1", "APH2": "2", "APH3": "2.5", "APH4": "3", "AP04": "4"}[code]}, want)
        return t if t in ("good", "warn") else ""
    return ""


def car(me, vin, rep, free, ad, match, want, odd=None, **kw):
    d = free["decoded"]
    title = rep["title"] if rep else (ad["title"] if ad else f"{d['year'] or ''} {d['model']}".strip())
    out = f'<p class="back"><a href="/">Found cars</a></p><div class="head"><h1>{e(title)}</h1><p class="vin">{e(vin)}</p></div>{f"<p class=act>{_links(ad['ad'])}</p>" if ad and _links(ad["ad"]) else ""}'
    if rep:
        if rep["pictures"]:
            extra = f" The record gives no {' or '.join(rep['guessed'])}, so that part of the drawing is a stand-in." if rep["guessed"] else ""
            out += '<section id="pics"><div class="pics">' + "".join(f'<figure><img src="{e(p["url"])}" alt="Drawing of the {e(p["view"].lower())} of this car" width="720" height="405" loading="lazy"><figcaption>{e(p["view"])}</figcaption></figure>' for p in rep["pictures"]) + \
                f'</div><p class="hint">Tesla\'s own drawings from this car\'s option codes, loaded from Tesla. Not photos of the car.{e(extra)}</p><p class="hint gone" hidden>Tesla has no drawing for this car\'s codes.</p></section>'
        out += f'<section class="bottom {match["level"]}"><h2>{icon(FIT[match["level"]])}{e(match["headline"])}</h2>{_notes(ad["notes"]) if ad else ""}<details><summary>Against the want list</summary>{_checks(match)}</details></section>'
        out += '<section class="tiles">' + "".join(f'<div class="tile {tone(v["key"], v, want)}"><p class="k">{icon(tone(v["key"], v, want))} {e(v["label"])}</p><h3>{e(v["answer"])}{_code(v["code"])}</h3><p>{e(v["why"])}</p></div>' for v in rep["verdicts"]) + "</section>"
        rows = "".join(f"<div><dt>{e(k)}</dt><dd>{e(iso(v) if k == 'Built' else v)}</dd></div>" for k, v in rep["facts"])
        b = rep["battery"]
        batt = f'{e(b["health"])} health' if b["health"] else "Health not published by Tesla for this car"
        batt += (f', {e(b["capacity"])}' if b["capacity"] else "") + (f'<small>Measured {e(iso(b["measured"]))}</small>' if b["measured"] else "")
        warr = "".join(f'<li>{e(w["name"])}: {"ended" if w["until"] < datetime.now().strftime("%Y-%m-%d") else "until"} about {e(iso(w["until"]))}, {e(w["miles"])}</li>' for w in rep["warranty"])
        out += f'<section><h2>The build</h2><dl class="facts">{rows}<div><dt>Battery</dt><dd>{batt}</dd></div><div><dt>Price when new</dt><dd>{e(rep["price"] or "Not in the record")}</dd></div></dl></section>'
        if warr:
            out += f'<section><h2>Tesla warranty, estimated</h2><ul class="plain">{warr}</ul><p class="hint">Counted from the build date. Tesla counts from the first delivery, so the real end is usually a little later, and Tesla can void it.</p></section>'
        eq = "".join(f'<details{" open" if g["group"].startswith(("Super", "Auto")) else ""}><summary>{e(g["group"])} <span>{len(g["items"])}</span></summary><table class="codes"><tbody>' +
                     "".join(f'<tr class="{code_tone(i["code"], want)}"><td><code>{e(i["code"] or "none")}</code></td><td>{icon(code_tone(i["code"], want)) + " " if code_tone(i["code"], want) else ""}{e(i["name"])}</td><td>{_price(i["price"])}</td></tr>' for i in g["items"]) + "</tbody></table></details>" for g in rep["equipment"])
        out += f'<section><h2>Every option code</h2>{eq or "<p>Tesla listed none.</p>"}<p class="hint">Prices are what each cost when the car was new.</p></section>'
    else:
        how, why = _could(d, ad)
        out += f'<section class="bottom"><h2>Tesla hasn\'t been asked about this car yet</h2><p>{e(how)}</p><p>{e(why)}</p>{picker(me, vin)}<p class="act"><a class="button open" href="https://tesla-info.com/car/US-{e(vin)}" target="_blank" rel="noopener noreferrer nofollow">See if tesla-info.com has it, free</a></p><p class="hint">It has some cars, from when Tesla listed them for sale.</p></section>'
        if ad:
            out += f'<section><h2>{icon(FIT[match["level"]])}{e(match["headline"])}</h2>{_call(ad["ad"])}{_checks(match)}</section>'
    if ad:
        out += f'<section><h2>What the ad says</h2><p class="meta">{"${:,}".format(ad["ad"]["price"]) if ad["ad"].get("price") is not None else "Price unknown"} · {"{:,} miles".format(ad["ad"]["miles"]) if ad["ad"].get("miles") is not None else "Miles unknown"} · {_place(ad)}{" · " + e(ad["ad"]["marketplace"]) if ad["ad"].get("marketplace") else ""}</p>{_ad_facts(ad)}{_call(ad["ad"]) if rep else ""}</section>'
    if free["recalls"] is None:
        rec = "<p>The federal recall list couldn't be loaded just now.</p>"
    else:
        rec = f'<p>{len(free["recalls"])} for every {e(d["year"])} {e(d["model"])}. Whether this car was already fixed isn\'t in this list: the free check on nhtsa.gov takes the VIN.</p>' + "".join(
            f'<details><summary>{e(r["part"].title())} <span>{e(r["date"])}{", software" if r["software"] else ""}{", don&#39;t drive or park inside" if r["park"] else ""}</span></summary><p>{e(r["summary"])}</p><p>{e(r["risk"])}</p><p>{e(r["fix"])}</p><p class="hint">Campaign {e(r["id"])}</p></details>' for r in free["recalls"])
    out += f"<section><h2>Recalls for this model and year</h2>{rec}</section>"
    fed = [["Built in", d["plant"] or d["country"]], ["Serial", d["serial"]]] + (free["build"] or [])
    out += "<section><h2>Federal build record</h2>" + ("" if free["build"] else "<p>It couldn't be loaded just now.</p>") + '<dl class="facts">' + "".join(f"<div><dt>{e(k)}</dt><dd>{e(v)}</dd></div>" for k, v in fed) + "</dl></section>"
    if rep:
        out += f'<section class="end"><p>Looked up {day(rep["looked_up"])} by {e(rep["by"])}. Opening it again is free.</p><p class="act"><a class="button open" href="/raw/{e(vin)}">Raw answer from Tesla</a></p>{f"<p class=hint>{e(_odd(odd))}</p>" if _odd(odd) else ""}{picker(me, vin, fresh=True)}</section>'
    return page(title, out, me, "", **kw)


def _could(d, ad):
    import match
    import vin as V
    state, why = V.could_have_sc01(d, None, match.trim(ad["ad"].get("trim")) if ad else None)
    head = {"yes": "It could have come with free Supercharging that transfers.", "maybe": "It might have come with free Supercharging that transfers.", "no": "It probably never had free Supercharging that transfers."}[state]
    return head, why + (". Only Tesla's record can confirm it." if state != "no" else ". Tesla's record would settle it.")


def _register(a, hid, host):
    """Tesla's one-time registration, as one button and the two things only the person can do."""
    from service import KEY_PATH
    done = a["registered"]
    at = (done or {}).get("domain") or host
    form = f"""<ol><li>At developer.tesla.com, open this app and add {f"<b>https://{e(at)}</b>" if at else "this page's https address"} as an <b>Allowed Origin</b>.</li>
<li>In Pangolin, open this page's resource, then <b>Rules</b>. Turn rules on and add one: <b>Bypass Auth</b>, <b>Path</b>, with this as the value. Tesla has to read the public key there without a login, and that path shows nothing else.<pre id="p{e(a["id"])}" tabindex="0">{KEY_PATH}</pre><button type="button" data-copy="p{e(a["id"])}">Copy</button></li>
<li>Press the button. The site makes the key, checks that it can be read, and registers the app. It's free, and safe to press again.
<form method="post" action="/accounts/register" class="row">{hid}<input type="hidden" name="id" value="{e(a["id"])}"><label>This page's address <input name="address" maxlength="200" value="{e(at)}" placeholder="finder.example.com" required></label><button>Register with Tesla</button></form></li></ol>"""
    if done:
        return f'<p>{icon("good")} Registered with Tesla for {e(done["domain"])} on {e(iso(done["at"]))}.</p><details><summary>Register it again</summary>{form}</details>'
    return f'<details><summary>Register with Tesla</summary><p class="hint">Tesla wants this once for every new app. Skip it if lookups already work, or if the app was registered somewhere else before.</p>{form}</details>'


def accounts(me, everyone, connector, month, stop, host="", **kw):
    hid = f'<input type="hidden" name="csrf" value="{e(me["csrf"])}">'
    mine = "".join(f"""<article class="acct"><div class="top"><div><h3>{e(a["name"])}</h3><p class="hint">Client ID ending {e(a["tail"])}</p></div><p class="price">{usd(a["left_cents"])}<small>left of $10.00</small></p></div>
<progress max="1000" value="{a["left_cents"]}">{usd(a["left_cents"])}</progress><p>{a["lookups_left"]} lookups before this site stops itself, {usd(stop)} into the month's credit.</p>
<form method="post" action="/accounts/used" class="row">{hid}<input type="hidden" name="id" value="{e(a["id"])}"><label>Tesla's page says I've used <span>$<input name="used" inputmode="decimal" size="6" value="{a["used_cents"] / 100:.2f}"></span></label><button>Correct it</button></form>
{_register(a, hid, host)}<form method="post" action="/accounts/remove" class="quiet">{hid}<input type="hidden" name="id" value="{e(a["id"])}"><button class="link" data-confirm="Remove this account? Saved cars stay.">Remove account</button></form></article>""" for a in me["accounts"])
    others = "".join(f'<li>{e(a["owner_name"])}: {e(a["name"])}, {usd(a["left_cents"])} left</li>' for a in everyone if a["owner"] != me["id"])
    if connector.get("person") == me["id"]:
        state = f"On since {iso(connector['seen'])}, and only for the key it first saw." if connector.get("key") else "On, and waiting for Claude's first connection."
        claude = f'<p>{e(state)}</p><form method="post" action="/connector" class="row">{hid}<button name="do" value="renew">I changed the key</button><button name="do" value="off">Turn it off</button></form>'
    elif connector.get("person"):
        claude = "<p>It's in use by someone else on this site.</p>"
    else:
        claude = f'<p>Off. Turning it on lets Claude save found cars, read the lists and look up VINs with your accounts only.</p><form method="post" action="/connector" class="row">{hid}<button name="do" value="on">Let Claude use my accounts</button></form>'
    return page("Accounts", f"""<div class="head"><h1>Accounts</h1></div><section><h2>Yours</h2>{mine or "<p>None yet. Add your own Tesla developer app below.</p>"}
<p class="hint">Credit is an estimate for {e(month)}. Tesla doesn't share the real balance, so correct it here if the same app is used elsewhere.</p><p><a href="/answers">Tesla's last answers to you</a>, errors included, and a test of its options call.</p></section>
<section><h2>Add your Tesla app</h2><form method="post" action="/accounts/add" class="stack" autocomplete="off">{hid}<label>Name <input name="name" maxlength="40" placeholder="Main" required></label>
<label>Client ID <input name="client_id" maxlength="200" required autocomplete="off" spellcheck="false"></label><label>Client secret <input name="client_secret" type="password" maxlength="400" required autocomplete="new-password"></label>
<button>Add it</button><p class="hint">Only add an app from your own Tesla account. Tesla's agreement doesn't allow sharing keys. Yours is locked before it's saved, is never shown again, and nobody else here can use it.</p></form></section>
{f"<section><h2>Everyone else</h2><ul class=plain>{others}</ul></section>" if others else ""}<section><h2>Claude's connector</h2>{claude}</section>""", me, "/accounts", **kw)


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


def _odd(u):
    """One line on what the site didn't recognize."""
    if not u or not (u["codes"] or u["fields"]):
        return ""
    n = lambda k, word: f"{len(u[k])} {word}{'' if len(u[k]) == 1 else 's'}"
    return "This site didn't recognize " + " and ".join(n(k, w) for k, w in (("codes", "option code"), ("fields", "field")) if u[k]) + " in it."


def _pre(body, id_):
    import json
    text = body if isinstance(body, str) else json.dumps(body, indent=2, ensure_ascii=False)
    return f'<p class="act"><button type="button" data-copy="{id_}">Copy</button></p><pre id="{id_}" tabindex="0">{e(text)}</pre>'


def raw(me, r, title, **kw):
    u = r["unknown"]
    odd = ""
    if _odd(u):
        odd = "<section><h2>" + icon("unk") + " Not recognized</h2><p>" + e(_odd(u)) + '</p><dl class="facts">' + "".join(f'<div><dt>Code</dt><dd><code>{e(c["code"])}</code> {e(c["name"] or "Tesla gives no name")}</dd></div>' for c in u["codes"]) + \
            "".join(f"<div><dt>Field</dt><dd><code>{e(f)}</code></dd></div>" for f in u["fields"]) + "</dl></section>"
    old = "" if r["whole"] else " It was saved by an older version, which kept only the fields it knew."
    return page("Raw answer", f"""<p class="back"><a href="/car/{e(r["vin"])}">Back to the car</a></p><div class="head"><h1>Raw answer</h1><p class="vin">{e(r["vin"])}</p></div>
<p class="hint">{e(title)}. What Tesla sent on {day(r["at"])}, as it came. Viewing it is free. Anything that could be a key or about a person is taken out before it's saved.{old}</p>{odd}
<section><h2>Tesla's answer</h2>{_pre(r["body"], "raw")}</section>""", me, "", **kw)


def _try(me):
    if not me["accounts"]:
        return ""
    return f"""<section><h2>Test Tesla's options call</h2><p>Tesla has a second call that gives a car's options. Its docs don't say whether it works for a car you don't own, so this asks it about one VIN and shows the answer below. Your Tesla app needs <b>Vehicle Information</b> ticked first.</p>
<p>Tesla lists no price for this call. Its ordinary data calls cost $0.002 each, even when refused. This site counts $0.10, the most Tesla lists for any one call, so the monthly stop still holds.</p>
<form method="post" action="/try-options" class="picker"><input type="hidden" name="csrf" value="{e(me["csrf"])}"><label>VIN <input name="vin" maxlength="24" autocomplete="off" autocapitalize="characters" spellcheck="false" placeholder="17 characters" required></label>{_accounts(me)}<button>Test it on this VIN</button></form></section>"""


def answers(me, rows, u, **kw):
    look = lambda a: "good" if a["status"] == 200 and a["said"].startswith(("Saved.", "Registered.", "It works")) else "warn"
    out = "".join(f"""<article class="car {"good" if look(a) == "good" else "near"}"><div class="top"><div><h2>{icon(look(a))} { {"sign-in": "Sign-in", "register": "Registration", "options": "Options test"}.get(a["step"], "Lookup") }: {e(a["status"] or "no answer")}</h2>
<p class="vin">{e(a["vin"] or "About the account, not a car")}</p></div><p class="hint">{datetime.fromtimestamp(a["at"]).strftime("%b %-d, %-I:%M %p")}<br>{e(a["account"])}</p></div><p>{e(a["said"])}</p><details{" open" if n == 0 and a["step"] == "options" else ""}><summary>What Tesla sent</summary>{_pre(a["body"], f"a{n}")}</details></article>""" for n, a in enumerate(rows))
    odd = ""
    if u["codes"] or u["fields"]:
        odd = f'<section><h2>{icon("unk")} Not recognized so far</h2><p class="hint">Over every saved car. This is what a fix would start from.</p><dl class="facts">' + "".join(
            f'<div><dt>{e(c["code"])}</dt><dd>{e(c["name"] or "Tesla gives no name")}<small>{c["cars"]} car{"" if c["cars"] == 1 else "s"}</small></dd></div>' for c in u["codes"][:100]) + "".join(
            f'<div><dt>Field</dt><dd><code>{e(f["field"])}</code><small>{f["cars"]} car{"" if f["cars"] == 1 else "s"}</small></dd></div>' for f in u["fields"][:100]) + "</dl></section>"
    return page("Tesla's answers", f"""<p class="back"><a href="/accounts">Accounts</a></p><div class="head"><h1>Tesla's last answers</h1></div>
<p class="hint">The last 100 to your own lookups and accounts, errors included. Only you see these. Keys and tokens are never kept.</p>{_try(me)}{odd}{out or '<div class="empty"><h2>Nothing yet</h2><p>The first lookup shows up here.</p></div>'}""", me, "", **kw)
