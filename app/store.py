"""Everything the site remembers. Preferences live in one config file, cars in one database."""
import base64
import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
OURS = ("connector", "people", "preferences")      # the only parts of the config file the site itself writes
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
"""]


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


def merge(base, over):
    """Defaults with a person's own settings on top, so an older config file never misses a new setting."""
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
            self._save({k: v for k, v in self.defaults.items() if k != "want"})
        try:
            raw = self._read()
            if any(k in raw for k in GONE):
                raw = {k: v for k, v in raw.items() if k not in GONE}
                self._save(raw)
            self.cfg = merge(self.defaults, raw)
        except (ValueError, TypeError) as e:
            raise CantStart(f"config.json has a mistake in it: {e}. Fix it and start again. Nothing was changed.")
        self.stamp = os.stat(self.path).st_mtime_ns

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

    # -- want lists, one for each person
    def want(self, pid=None):
        """This person's own list. Until they save one, a `want` in the config file is used, and without that the defaults."""
        with self.lock:
            cfg = self.settings()
            own = cfg["preferences"].get(pid) if pid else None
            return merge(self.defaults["want"], own) if isinstance(own, dict) else cfg["want"]

    def want_from(self, pid):
        """Where that list comes from: own, file or none. The defaults, also as an older version wrote them to the file, are none."""
        with self.lock:
            cfg = self.settings()
            return "own" if isinstance(cfg["preferences"].get(pid), dict) else "file" if cfg["want"] != self.defaults["want"] else "none"

    def save_want(self, pid, want):
        with self.lock:
            self.settings()["preferences"][pid] = want
            self.save()

    # -- cars found in ads
    def save_found(self, vin, ad, by, dismissed=None):
        """Add or update. Only the fields given change, price changes keep their day, every ad link is kept."""
        with self.lock:
            row = self.db.execute("SELECT * FROM found WHERE vin=?", (vin,)).fetchone()
            now, today = time.time(), datetime.now().strftime("%Y-%m-%d")
            old = json.loads(row["ad"]) if row else {}
            if not row and self.db.execute("SELECT COUNT(*) FROM found").fetchone()[0] >= 20000:
                raise Problem("The list of found cars is full.")
            new = {**old, **{k: v for k, v in ad.items() if v is not None}}
            new["found"] = min(x for x in (old.get("found"), ad.get("found") or (None if row else today)) if x)
            new["seen"] = max(x for x in (old.get("seen"), ad.get("seen") or today) if x)
            ads = [a for a in old.get("ads", []) if a["link"] != ad.get("link")]
            if ad.get("link"):
                ads.append({"link": ad["link"], "marketplace": ad.get("marketplace"), "seen": new["seen"]})
            new["ads"] = ads[-20:]
            if ad.get("price") is not None and ad["price"] != old.get("price"):
                self.db.execute("INSERT OR REPLACE INTO prices VALUES(?,?,?)", (vin, ad.get("seen") or today, ad["price"]))
            gone = int(bool(dismissed)) if dismissed is not None else (row["dismissed"] if row else 0)
            self.db.execute("INSERT OR REPLACE INTO found(vin,ad,added_by,added,updated,dismissed) VALUES(?,?,?,?,?,?)",
                            (vin, json.dumps(new), row["added_by"] if row else by, row["added"] if row else now, now, gone))
            self.db.commit()
            return "updated" if row else "added"

    def dismiss(self, vin, on):
        with self.lock:
            n = self.db.execute("UPDATE found SET dismissed=?, updated=? WHERE vin=?", (int(on), time.time(), vin)).rowcount
            self.db.commit()
        if not n:
            raise Problem("That car isn't on the list.")

    def found(self, vin=None, dismissed=False):
        with self.lock:
            rows = self.db.execute("SELECT * FROM found WHERE vin=?", (vin,)).fetchall() if vin else \
                self.db.execute("SELECT * FROM found WHERE dismissed=? ORDER BY added DESC", (int(dismissed),)).fetchall()
            prices = {}
            for p in self.db.execute("SELECT * FROM prices ORDER BY day").fetchall():
                prices.setdefault(p["vin"], []).append({"day": p["day"], "price": p["price"]})
        return [{"vin": r["vin"], "ad": json.loads(r["ad"]), "added_by": r["added_by"], "added": r["added"], "dismissed": bool(r["dismissed"]),
                 "prices": prices.get(r["vin"], [])} for r in rows]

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
