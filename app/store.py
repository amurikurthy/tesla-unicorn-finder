"""Everything the site remembers. The want list lives in one config file, cars in one database."""
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime

import same

HERE = os.path.dirname(os.path.abspath(__file__))
OURS = ("connector", "people", "want_list")      # the only parts of the config file the site itself writes
GONE = ("accounts", "tesla_keys", "stop_at_cents", "connector_port")  # what only version 1 used, saved Tesla app keys included. Deleted on the first start

# Every change to the saved data's shape is one more step here. Never edit a step that has shipped.
STEPS = ["""
    CREATE TABLE cars(vin TEXT PRIMARY KEY, record TEXT NOT NULL, at REAL NOT NULL, person TEXT, account TEXT);
    CREATE TABLE older(id INTEGER PRIMARY KEY, vin TEXT, record TEXT, at REAL);
    CREATE TABLE usage(id INTEGER PRIMARY KEY, credit TEXT, month TEXT, at REAL, vin TEXT, cents INTEGER, state TEXT);
    CREATE INDEX usage_by ON usage(credit, month);
    CREATE TABLE facts(key TEXT PRIMARY KEY, body TEXT, at REAL);
    CREATE TABLE found(vin TEXT PRIMARY KEY, ad TEXT NOT NULL, added_by TEXT, added REAL, updated REAL, dismissed INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE prices(vin TEXT, day TEXT, price INTEGER, PRIMARY KEY(vin, day));
""", """
    CREATE TABLE raw(vin TEXT PRIMARY KEY, body TEXT NOT NULL, at REAL NOT NULL);
    CREATE TABLE answers(id INTEGER PRIMARY KEY, at REAL NOT NULL, person TEXT, account TEXT, vin TEXT, step TEXT, status INTEGER, body TEXT, said TEXT);
    CREATE INDEX answers_by ON answers(person, id);
""", """
    DROP TABLE cars;
    DROP TABLE older;
    DROP TABLE usage;
    DROP TABLE facts;
    DROP TABLE raw;
    DROP TABLE answers;
""", """
    CREATE TABLE car(id INTEGER PRIMARY KEY AUTOINCREMENT, vin TEXT UNIQUE, ad TEXT NOT NULL, mine TEXT NOT NULL DEFAULT '{}', added_by TEXT, added REAL, updated REAL,
        answer TEXT, reasons TEXT NOT NULL DEFAULT '[]', words TEXT, answered REAL, touched REAL);
    INSERT INTO car(vin,ad,added_by,added,updated,answer,answered,touched) SELECT vin,ad,added_by,added,updated,CASE dismissed WHEN 1 THEN 'no' END,CASE dismissed WHEN 1 THEN updated END,CASE dismissed WHEN 1 THEN updated END
        FROM found ORDER BY added;
    CREATE TABLE price(car INTEGER, day TEXT, price INTEGER, PRIMARY KEY(car, day));
    INSERT INTO price SELECT car.id, prices.day, prices.price FROM prices JOIN car ON car.vin=prices.vin;
    CREATE TABLE known(key TEXT, car INTEGER, PRIMARY KEY(key, car));
    CREATE TABLE pair(a INTEGER, b INTEGER, say TEXT, PRIMARY KEY(a, b));
    DROP TABLE found;
    DROP TABLE prices;
""", """
    ALTER TABLE car ADD COLUMN memo TEXT;
"""]


STAYS = {"vin": "only the person can take a VIN off a car", "link": "ad links are kept, so send status gone if the ad is over", "status": "send for sale, sold or gone instead",
         "found": "send the right day instead", "seen": "send the right day instead"}   # what a car always has once it has it
HIDDEN = ("vin", "not_links", "status_at")   # kept beside what a person set by hand, and not a fact of their own


class CantStart(Exception):
    """The saved data or config can't be used as it is. Nothing was changed."""


class Problem(Exception):
    """Something to tell the person in plain words."""


def upgrade(path, steps=None):
    """Open the database, bringing an older one up to date. The old one is copied first, and a failed step changes nothing."""
    steps = STEPS if steps is None else steps
    fresh = not os.path.exists(path)
    db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    os.chmod(path, 0o600)
    try:
        have = db.execute("PRAGMA user_version").fetchone()[0]
        if have > len(steps):
            raise CantStart(f"The saved cars were made by a newer version of this site (data version {have}, this one knows {len(steps)}). "
                            "Pull the newest image. Nothing was changed.")
        if have < len(steps) and not fresh and have:
            copy = f"{path}.before-{len(steps)}-{datetime.now():%Y%m%d-%H%M%S}"
            keep = sqlite3.connect(copy)
            with keep:
                db.backup(keep)
            keep.close()
            os.chmod(copy, 0o600)
            print(f"Upgrading the saved cars from data version {have} to {len(steps)}. The old data is kept in {os.path.basename(copy)}.", flush=True)
        if have < len(steps):
            db.execute("BEGIN EXCLUSIVE")
            try:
                for n in range(have, len(steps)):
                    for stmt in filter(str.strip, steps[n].split(";")):
                        db.execute(stmt)
                db.execute(f"PRAGMA user_version={len(steps)}")
                db.execute("COMMIT")
            except sqlite3.Error as e:
                db.execute("ROLLBACK")
                raise CantStart(f"Upgrading the saved cars failed, so they were left exactly as they were ({e}). Go back to the image you had, or pull a newer one.")
    except sqlite3.DatabaseError as e:
        db.close()
        raise CantStart(f"The saved cars in {os.path.basename(path)} can't be read ({e}). Nothing was changed.")
    except CantStart:
        db.close()
        raise
    db.isolation_level = ""
    db.row_factory = sqlite3.Row
    return db


def whole(v, top):
    """A whole number from 21500, "$21,500", "58k" or "58,000 miles", or None when nothing was given."""
    if v in (None, "") or isinstance(v, bool):
        return None
    m = re.fullmatch(r"\$?\s*([\d,]+(?:\.\d+)?)\s*(k)?\s*(?:mi|miles)?\.?", str(v).strip().lower())
    if not m:
        raise Problem("Year, price and miles have to be numbers.")
    n = round(float(m[1].replace(",", "") or 0) * (1000 if m[2] else 1))
    if not 0 <= n <= top:
        raise Problem("Year, price or miles is out of range.")
    return n


def sale(ads):
    """Where a car stands, going by its ads: (for sale, sold, gone or None, day last checked, when that was noted). One live ad is enough to be for sale."""
    if not ads:
        return None, None, 0
    states = [a.get("state") or "for sale" for a in ads]
    now = next(s for s in ("for sale", "sold", "gone") if s in states)
    return now, max(a.get("checked") or a.get("seen") or "" for a in ads) or None, max(a.get("at") or 0 for a in ads)


def shown(ad, mine):
    """What the page shows for a car: what was read, with what a person set by hand on top."""
    out = {**ad, **{k: v for k, v in mine.items() if k not in HIDDEN}}
    out["ads"] = [a for a in ad.get("ads", []) if same.link_key(a["link"]) not in mine.get("not_links", [])]
    if mine.get("link"):
        out["ads"] = [a for a in out["ads"] if same.link_key(a["link"]) != same.link_key(mine["link"])] + [{"link": mine["link"], "marketplace": out.get("marketplace"), "seen": out.get("seen")}]
    for k, name in (("marketplace", "marketplace"), ("seen_on", "via")):  # by hand means the ad the page shows first
        if out["ads"] and k in mine:
            out["ads"][-1] = {**out["ads"][-1], name: mine[k]}
    out["link"] = out["ads"][-1]["link"] if out["ads"] else None
    out["status"], out["checked"], at = sale(out["ads"])
    if "status" in mine:
        if out["status"] and out["status"] != mine["status"] and at > mine.get("status_at", 0):
            out["status_news"] = out["status"]  # an ad says otherwise since. Shown to the person, never applied
        out["status"] = mine["status"]
    return out


def merge(base, over):
    """Defaults with the file's own settings on top, so an older config file never misses a new setting."""
    out = dict(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in OURS else v
    return out


class Store:
    def __init__(self, config_dir, data_dir):
        os.makedirs(config_dir, exist_ok=True)
        os.makedirs(data_dir, exist_ok=True)
        self.lock = threading.RLock()
        self.path = os.path.join(config_dir, "config.json")
        with open(os.path.join(HERE, "default-config.json"), encoding="utf-8") as f:
            self.defaults = json.load(f)
        self.csrf_key = self._secret(os.path.join(data_dir, "secret.key"))
        self.trouble = None
        self._load()
        self.db = upgrade(os.path.join(data_dir, "cars.db"))
        with self.db:
            for r in self.db.execute("SELECT id, ad FROM car").fetchall():
                self._know(r["id"], json.loads(r["ad"]).get("ads", []))

    # -- files
    @staticmethod
    def _write(path, data):
        tmp = f"{path}.{secrets.token_hex(4)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def _secret(self, path):
        """What the page's forms are signed with, made once."""
        if not os.path.exists(path):
            self._write(path, secrets.token_urlsafe(32).encode())
        with open(path, "rb") as f:
            return hashlib.sha256(b"csrf" + f.read().strip()).digest()

    def _read(self):
        with open(self.path, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("it isn't a JSON object")
        return raw

    def _load(self):
        if not os.path.exists(self.path):
            self._save({k: v for k, v in self.defaults.items() if k != "want_list"})
        try:
            raw = self._read()
            if any(k in raw for k in GONE):
                raw = {k: v for k, v in raw.items() if k not in GONE}
                self._save(raw)
            if "want_list" not in raw and (old := self._old_list(raw)):
                raw = {**raw, "want_list": old}
                self._save(raw)
            self.cfg = merge(self.defaults, raw)
        except (ValueError, TypeError) as e:
            raise CantStart(f"config.json has a mistake in it: {e}. Fix it and start again. Nothing was changed.")
        self.stamp = os.stat(self.path).st_mtime_ns

    def _old_list(self, raw):
        """Before 2.1 everyone had preferences of their own. The list Claude used becomes the one shared list, and the old ones stay in the file, unread."""
        own, who = raw.get("preferences"), (raw.get("connector") or {}).get("person")
        own = {k: v for k, v in own.items() if isinstance(v, dict)} if isinstance(own, dict) else {}
        typed = raw.get("want") if isinstance(raw.get("want"), dict) and raw["want"].get("models") != [] else None
        old = own.get(who) or typed or next(iter(own.values()), None)
        if not old:
            return None
        return {k: v for k, v in {**self.defaults["want_list"], **old}.items() if v or (k == "performance_cars" and v is False)}

    def _save(self, raw):
        self._write(self.path, (json.dumps(raw, indent=2, ensure_ascii=False) + "\n").encode())

    def settings(self):
        """The config, read again when the file was edited by hand. A mistake in it keeps the last good one."""
        with self.lock:
            try:
                if os.stat(self.path).st_mtime_ns != self.stamp:
                    self._load()
                self.trouble = None
            except (CantStart, OSError) as e:
                self.trouble = str(e)
            return self.cfg

    def save(self):
        """Write back only what the site owns. Everything the person typed in the file stays as it is."""
        try:
            raw = self._read()
        except (ValueError, OSError):
            raise Problem("config.json has a mistake in it, so nothing can be saved until it's fixed.")
        raw.update({k: self.cfg[k] for k in OURS})
        self._save(raw)
        self.stamp = os.stat(self.path).st_mtime_ns

    # -- people
    def person(self, pid, name, email):
        with self.lock:
            now = {"name": name or email or pid.split(":", 1)[1], "email": email or ""}
            if self.settings()["people"].get(pid) != now:
                self.cfg["people"][pid] = now
                try:
                    self.save()
                except Problem:  # a mistake in the config file is shown on the page, and doesn't lock anyone out
                    pass
            return {"id": pid, **now}

    # -- the want list, one for everyone
    def want(self):
        with self.lock:
            now = self.settings().get("want_list")
            return dict(now if isinstance(now, dict) else self.defaults["want_list"])

    def save_want(self, want):
        with self.lock:
            self.settings()["want_list"] = want
            self.save()

    # -- cars found in ads. `ad` holds what was read, `mine` what a person set by hand on the page, which always wins.
    # answer, reasons and words are a person's own verdict, memo is a note to themselves that says nothing about it, and nothing Claude saves ever touches them
    def _one(self, sql, *args):
        return self.db.execute("SELECT * FROM car WHERE " + sql, args).fetchone()

    def _know(self, cid, ads):
        for a in ads:
            if same.link_key(a["link"]):
                self.db.execute("INSERT OR IGNORE INTO known VALUES(?,?)", ("link:" + same.link_key(a["link"]), cid))

    def _by_vin(self, vin):
        """The car with this VIN, or the one that had it before someone corrected it."""
        return self._one("vin=?", vin) or self._one("id IN (SELECT car FROM known WHERE key=?)", "vin:" + vin)

    def _by_link(self, link):
        key = same.link_key(link)
        return self.db.execute("SELECT * FROM car WHERE id IN (SELECT car FROM known WHERE key=?) ORDER BY updated DESC", ("link:" + key,)).fetchall() if key else []

    @staticmethod
    def _facts(row):
        return same.facts(shown(json.loads(row["ad"]), json.loads(row["mine"])), row["vin"])

    def _which(self, vin, ad):
        """(the car an ad is for or None, how that's known, cars it might be)."""
        row = vin and self._by_vin(vin)
        if row:
            return row, "vin", []
        new, linked = same.facts(ad, vin), self._by_link(ad.get("link"))
        fits = [r for r in linked if not (vin and r["vin"])]
        if len(fits) > 1:  # one address for several cars, like a dealer's list
            fits = [r for r in fits if same.compare(new, self._facts(r)) != "no"]
        if len(fits) == 1:
            return fits[0], "link", []
        if fits or linked:
            return None, None, fits or linked
        sure = [r for r in self.db.execute("SELECT * FROM car" + (" WHERE vin IS NULL" if vin else "")).fetchall() if same.compare(new, self._facts(r)) == "same"]
        return (sure[0], "details", []) if len(sure) == 1 else (None, None, sure)

    def check(self, vin, ad):
        """Whether an ad's car is on the list already, without saving anything: (known, maybe or new, how that's known, ids)."""
        with self.lock:
            row, how, maybe = self._which(vin, ad)
            if row:  # details alone never make it known, since a search result shows too few of them
                return "maybe" if how == "details" else "known", how, [row["id"]]
            new = same.facts(ad, vin)
            ids = [r["id"] for r in maybe] + [r["id"] for r in self.db.execute("SELECT * FROM car" + (" WHERE vin IS NULL" if vin else "")).fetchall() if same.compare(new, self._facts(r)) != "no"]
            return ("maybe" if ids else "new"), None, list(dict.fromkeys(ids))[:5]

    def save_found(self, vin, ad, by, cid=None, clear=()):
        """Add or update. Only the fields given change, the ones in clear go back to not stated, price changes keep their day, every ad link is kept, and nothing set by hand is touched.
        Returns {id, vin, did, by, kept, cleared, not_cleared, maybe, answer}."""
        with self.lock, self.db:
            if cid:
                row, how, maybe = self._one("id=?", cid), "id", []
                if not row:
                    raise Problem(f"There's no car {cid} on the list.")
                owner = vin and self._by_vin(vin)
                if owner and owner["id"] != cid or vin and not owner and row["vin"]:
                    raise Problem(f"Car {cid} has another VIN." + (f" This one is car {owner['id']}." if owner else ""))
            else:
                row, how, maybe = self._which(vin, ad)
            now, today = time.time(), datetime.now().strftime("%Y-%m-%d")
            old, mine = (json.loads(row["ad"]), json.loads(row["mine"])) if row else ({}, {})
            if not row and self.db.execute("SELECT COUNT(*) FROM car").fetchone()[0] >= 20000:
                raise Problem("The list of found cars is full.")
            ad, state = {k: v for k, v in ad.items() if k != "status"}, ad.get("status")
            had = {**shown(old, mine), "vin": row["vin"]} if row else {}
            if row and state is None and set(clear) - {"vin", "link"} and not any(v is not None for k, v in ad.items() if k != "link"):
                state = "couldn't check"  # only taking something back says nothing about whether the ad is still up
            clear = [k for k in clear if had.get(k) is not None or old.get(k) is not None]
            stuck = {k: STAYS[k] for k in clear if k in STAYS}
            if how == "details":  # not surely the same car, and another ad's facts aren't this one's to take back
                stuck = {k: "this car was only recognized by its details, so send its id" for k in clear}
            elif "why" in clear and {**old, **{k: v for k, v in ad.items() if v is not None}}.get("not_a_match") and "not_a_match" not in clear:
                stuck["why"] = "a car that's not a match needs a reason"
            clear = [k for k in clear if k not in stuck]
            here = state in (None, "for sale")  # anything else isn't a sighting: the last day it was seen for sale stays
            new = {k: v for k, v in {**old, **{k: v for k, v in ad.items() if v is not None}}.items() if k not in clear}
            new["found"] = min(x for x in (old.get("found"), ad.get("found") or (None if row else today)) if x)
            new["seen"] = max(x for x in (old.get("seen"), ad.get("seen") or (today if here or not row else None)) if x)
            key = same.link_key(ad.get("link"))
            ads = old.get("ads", [])
            one = next((a for a in ads if same.link_key(a["link"]) == key), None) if key else ads[-1] if ads else None
            if one or key:
                one = {**(one or {"link": ad["link"], "marketplace": None, "seen": None})}
                one.update({"link": ad.get("link") or one["link"], "marketplace": ad.get("marketplace") or (None if "marketplace" in clear else one["marketplace"]),
                            "via": ad.get("seen_on") or (None if "seen_on" in clear else one.get("via"))})
                if state != "couldn't check":
                    one.update(state=state or "for sale", checked=ad.get("seen") or today, at=now)
                one["seen"] = max(one.get("seen") or "", new["seen"] if here else "") or None
                ads = [a for a in ads if same.link_key(a["link"]) != same.link_key(one["link"])] + [one]
            new["ads"] = ads[-20:]
            if row:
                keep = row["vin"] if "vin" in mine else row["vin"] or vin
                self.db.execute("UPDATE car SET vin=?, ad=?, updated=? WHERE id=?", (keep, json.dumps(new), now, row["id"]))
                cid = row["id"]
            else:
                keep = vin
                cid = self.db.execute("INSERT INTO car(vin,ad,added_by,added,updated) VALUES(?,?,?,?,?)", (vin, json.dumps(new), by, now, now)).lastrowid
            if ad.get("price") is not None and ad["price"] != old.get("price"):
                self.db.execute("INSERT OR REPLACE INTO price VALUES(?,?,?)", (cid, ad.get("seen") or today, ad["price"]))
            self._know(cid, new["ads"][-1:])
            for r in self._by_link(ad.get("link")) if keep and how != "id" else []:
                if not r["vin"] and "vin" not in json.loads(r["mine"]):  # the same ad, saved before its VIN was known
                    self._merge(cid, r["id"])
            for r in maybe:
                self.db.execute("INSERT OR IGNORE INTO pair VALUES(?,?,?)", (*sorted((cid, r["id"])), "link" if vin and r["vin"] else "maybe"))
            self._flag(cid)
            kept = [k for k, v in ad.items() if v is not None and k != "link" and k in mine and mine[k] != v]
            kept += ["status"] * bool("status" in mine and state in ("for sale", "sold", "gone") and state != mine["status"])
            kept += ["vin"] * bool(vin and vin != keep) + ["link"] * bool(key and key in mine.get("not_links", []))
            kept += [k for k in clear if mine.get(k) is not None]
            return {"id": cid, "vin": keep, "did": "updated" if row else "added", "by": how, "kept": kept, "cleared": [k for k in clear if k not in kept], "not_cleared": stuck, "maybe": self.maybe(cid), "answer": self._one("id=?", cid)["answer"]}

    def _flag(self, cid):
        """Note which other cars this one could be. Two cars with VINs of their own never are."""
        me = self._one("id=?", cid)
        mine = self._facts(me)
        for r in self.db.execute("SELECT * FROM car WHERE id<>?" + (" AND vin IS NULL" if me["vin"] else ""), (cid,)).fetchall():
            if same.compare(mine, self._facts(r)) != "no":
                self.db.execute("INSERT OR IGNORE INTO pair VALUES(?,?,'maybe')", tuple(sorted((cid, r["id"]))))

    def maybe(self, cid):
        """Ids of cars that could be this one, going by what's known now."""
        with self.lock:
            me, out = self._one("id=?", cid), []
            for p in self.db.execute("SELECT * FROM pair WHERE (a=? OR b=?) AND say<>'apart'", (cid, cid)).fetchall():
                other = self._one("id=?", p["b"] if p["a"] == cid else p["a"])
                if other and (p["say"] == "link" or not (me["vin"] and other["vin"]) and same.compare(self._facts(me), self._facts(other)) != "no"):
                    out.append(other["id"])
            return out

    def _merge(self, keep, gone):
        """Two rows become one. The newer ad's words win, by-hand ones over both, and links and prices of both stay."""
        a, b = self._one("id=?", keep), self._one("id=?", gone)
        x, y = json.loads(a["ad"]), json.loads(b["ad"])
        ad = {**x, **y} if (y.get("seen") or "") > (x.get("seen") or "") else {**y, **x}
        ad["found"], ad["seen"] = min(x["found"], y["found"]), max(x["seen"], y["seen"])
        ads = {same.link_key(i["link"]): i for i in sorted(x.get("ads", []) + y.get("ads", []), key=lambda i: (i.get("at") or 0, i.get("seen") or ""))}
        ad["ads"] = list(ads.values())[-20:]
        m, n = json.loads(a["mine"]), json.loads(b["mine"])
        mine = {**m, **n}
        for k, v in (("vin", m.get("vin")), ("not_links", list(dict.fromkeys(m.get("not_links", []) + n.get("not_links", []))))):
            if v:
                mine[k] = v
            else:
                mine.pop(k, None)
        for p in self.db.execute("SELECT * FROM price WHERE car=?", (gone,)).fetchall():
            self.db.execute("INSERT OR IGNORE INTO price VALUES(?,?,?)", (keep, p["day"], p["price"]))
        for k in self.db.execute("SELECT key FROM known WHERE car=?", (gone,)).fetchall():
            self.db.execute("INSERT OR IGNORE INTO known VALUES(?,?)", (k["key"], keep))
        for p in self.db.execute("SELECT * FROM pair WHERE a=? OR b=?", (gone, gone)).fetchall():
            other = p["b"] if p["a"] == gone else p["a"]
            if other != keep:
                self.db.execute("INSERT OR IGNORE INTO pair VALUES(?,?,?)", (*sorted((keep, other)), p["say"]))
        self.db.execute("DELETE FROM pair WHERE a=? OR b=?", (gone, gone))
        for t, k in (("known", "car"), ("price", "car"), ("car", "id")):
            self.db.execute(f"DELETE FROM {t} WHERE {k}=?", (gone,))
        if b["vin"]:
            self.db.execute("INSERT OR IGNORE INTO known VALUES(?,?)", ("vin:" + b["vin"], keep))
        last = b if (b["answered"] or 0) > (a["answered"] or 0) else a
        self.db.execute("UPDATE car SET vin=?, ad=?, mine=?, added=?, updated=?, answer=?, reasons=?, words=?, answered=?, touched=?, memo=? WHERE id=?",
                        (a["vin"], json.dumps(ad), json.dumps(mine), min(a["added"], b["added"]), time.time(), last["answer"], last["reasons"], last["words"], last["answered"], max(a["touched"] or 0, b["touched"] or 0) or None,
                         "\n".join(dict.fromkeys(x for x in (a["memo"], b["memo"]) if x)) or None, keep))

    def edit(self, cid, changes):
        """What a person set by hand: {field: value or None}. Setting a field back to what the ad said hands it back to Claude. Returns (id, whether two cars became one)."""
        with self.lock, self.db:
            row = self._one("id=?", cid)
            if not row:
                raise Problem("That car isn't on the list any more.")
            ad, mine, joined = json.loads(row["ad"]), json.loads(row["mine"]), False
            for k, v in changes.items():
                if k == "vin":
                    continue
                if k == "link":
                    was = [same.link_key(a["link"]) for a in shown(ad, mine)["ads"][-1:]]
                    mine["not_links"] = [x for x in dict.fromkeys(mine.get("not_links", []) + was) if x != same.link_key(v)]
                    if v:
                        self._know(cid, [{"link": v}])
                if v == (sale(shown(ad, {x: y for x, y in mine.items() if x != "status"})["ads"])[0] if k == "status" else ad.get(k)) and k != "link":
                    mine.pop(k, None)
                else:
                    mine[k] = v
                    if k == "status":
                        mine["status_at"] = time.time()
            if "vin" in changes and changes["vin"] != row["vin"]:
                vin = mine["vin"] = changes["vin"]
                if row["vin"]:
                    self.db.execute("INSERT OR IGNORE INTO known VALUES(?,?)", ("vin:" + row["vin"], cid))
                self.db.execute("DELETE FROM known WHERE key=?", (f"vin:{vin}",))
                other = vin and self._one("vin=?", vin)
                self.db.execute("UPDATE car SET vin=?, mine=? WHERE id=?", (None if other else vin, json.dumps(mine), cid))
                if other:
                    self._merge(other["id"], cid)
                    cid, joined = other["id"], True
                    mine = {**json.loads(self._one("id=?", cid)["mine"]), "vin": vin}
            self.db.execute("UPDATE car SET mine=?, updated=?, touched=? WHERE id=?", (json.dumps(mine), time.time(), time.time(), cid))
            self._flag(cid)
            return cid, joined

    def hand_back(self, cid):
        """Drop what was set by hand, so the ads' words show again. A corrected VIN and link stay."""
        with self.lock, self.db:
            row = self._one("id=?", cid)
            if row:
                mine = {k: v for k, v in json.loads(row["mine"]).items() if k in ("vin", "link", "not_links")}
                self.db.execute("UPDATE car SET mine=?, touched=? WHERE id=?", (json.dumps(mine), time.time(), cid))

    def settle(self, a, b, are_one):
        """A person's answer to "maybe the same car as". Returns the id that's left."""
        with self.lock, self.db:
            x, y = self._one("id=?", a), self._one("id=?", b)
            if not x or not y or a == b:
                raise Problem("One of those cars isn't on the list any more.")
            if not are_one:
                self.db.execute("INSERT OR REPLACE INTO pair VALUES(?,?,'apart')", tuple(sorted((a, b))))
                return a
            if x["vin"] and y["vin"]:
                raise Problem("Those two have different VINs. If one is misread, correct it, and they become one.")
            keep, gone = (b, a) if y["vin"] or not x["vin"] and b < a else (a, b)
            self._merge(keep, gone)
            return keep

    def answer(self, cid, answer, reasons=(), words=None):
        """Interested (yes), not interested (no), or None to take it back. Only a person on the page gets here."""
        with self.lock, self.db:
            now = time.time()
            if not self.db.execute("UPDATE car SET answer=?, reasons=?, words=?, answered=?, touched=? WHERE id=?",
                                   (answer, json.dumps(list(reasons) if answer else []), words if answer else None, now, now, cid)).rowcount:
                raise Problem("That car isn't on the list any more.")

    def note(self, cid, memo):
        """A person's note to themselves on a car. It isn't an answer, so it changes nothing else."""
        with self.lock, self.db:
            if not self.db.execute("UPDATE car SET memo=?, touched=? WHERE id=?", (memo or None, time.time(), cid)).rowcount:
                raise Problem("That car isn't on the list any more.")

    def found(self, vin=None, cid=None, link=None):
        """Every car, or the ones with this VIN, id or ad link."""
        with self.lock:
            rows = [self._one("id=?", cid)] if cid else [self._by_vin(vin)] if vin else self._by_link(link) if link else self.db.execute("SELECT * FROM car ORDER BY added DESC").fetchall()
            prices, paired = {}, {x for p in self.db.execute("SELECT a, b FROM pair WHERE say<>'apart'") for x in p}
            for p in self.db.execute("SELECT * FROM price ORDER BY day").fetchall():
                prices.setdefault(p["car"], []).append({"day": p["day"], "price": p["price"]})
            out = []
            for r in filter(None, rows):
                ad, mine = json.loads(r["ad"]), json.loads(r["mine"])
                out.append({"id": r["id"], "vin": r["vin"], "ad": shown(ad, mine), "by_hand": {k: {"now": v, "ad_said": ad.get(k)} for k, v in mine.items() if k == "vin" or k not in HIDDEN},
                            "added_by": r["added_by"], "added": r["added"], "touched": r["touched"], "prices": prices.get(r["id"], []), "maybe": self.maybe(r["id"]) if r["id"] in paired else [],
                            "answer": r["answer"], "reasons": json.loads(r["reasons"]), "words": r["words"], "answered": r["answered"], "memo": r["memo"]})
            return out

    # -- Claude's connector
    def connector(self):
        with self.lock:
            return dict(self.settings().get("connector") or {})

    def set_connector(self, person, key=None, seen=None):
        with self.lock:
            self.settings()["connector"] = {"person": person, "key": key, "seen": seen}
            self.save()

    def csrf(self, pid):
        return base64.urlsafe_b64encode(hashlib.blake2b(pid.encode(), key=self.csrf_key, digest_size=24).digest()).decode()
