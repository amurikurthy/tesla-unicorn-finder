"""Everything the site remembers. Accounts live in one config file, cars in one database."""
import base64
import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_public_key

CREDIT = 1000        # Tesla's monthly discount per account, in cents
PRICE = 10           # one specs lookup, in cents
ANSWERS = 100        # Tesla's last answers kept for each person
HERE = os.path.dirname(os.path.abspath(__file__))
OURS = ("connector", "people", "accounts", "preferences", "tesla_keys")   # the only parts of the config file the site itself writes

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
"""]


class CantStart(Exception):
    """The saved data or config can't be used as it is. Nothing was changed."""


class Problem(Exception):
    """Something to tell the person in plain words."""


def point(pem):
    """A public key the way Tesla's answers write it."""
    return load_pem_public_key(pem.encode()).public_bytes(Encoding.X962, PublicFormat.UncompressedPoint).hex()


def month(now=None):
    return datetime.fromtimestamp(now or time.time(), timezone.utc).strftime("%Y-%m")


def digest(text):
    return hashlib.sha256(str(text).encode()).hexdigest()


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
        self.crypt = Fernet(self._secret(os.path.join(data_dir, "secret.key")))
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
        if not os.path.exists(path):
            self._write(path, Fernet.generate_key())
        with open(path, "rb") as f:
            key = f.read().strip()
        self.csrf_key = hashlib.sha256(b"csrf" + key).digest()
        return key

    def _read(self):
        with open(self.path, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("it isn't a JSON object")
        return raw

    def _load(self):
        if not os.path.exists(self.path):
            self._write(self.path, (json.dumps({k: v for k, v in self.defaults.items() if k != "want"}, indent=2) + "\n").encode())
        try:
            raw = self._read()
            cfg = merge(self.defaults, raw)
            cfg["stop_at_cents"] = max(0, min(int(cfg["stop_at_cents"]), CREDIT - PRICE))  # never up to the free credit itself
        except (ValueError, TypeError) as e:
            raise CantStart(f"config.json has a mistake in it: {e}. Fix it and start again. Nothing was changed.")
        self.stamp = os.stat(self.path).st_mtime_ns
        changed = False
        for a in cfg["accounts"]:
            for k in ("client_id", "client_secret"):  # a value typed in by hand is locked the first time it's read
                if a.get(k) and not str(a[k]).startswith("locked:"):
                    if k == "client_id":
                        a["credit"], a["tail"] = digest(a[k])[:24], str(a[k])[-4:]
                    a[k], changed = self._lock(a[k]), True
            if not a.get("id"):
                a["id"], changed = "a" + secrets.token_hex(5), True
        self.cfg = cfg
        if changed:
            self.save()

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
        self._write(self.path, (json.dumps(raw, indent=2, ensure_ascii=False) + "\n").encode())
        self.stamp = os.stat(self.path).st_mtime_ns

    def _lock(self, value):
        return "locked:" + self.crypt.encrypt(str(value).encode()).decode()

    def _open(self, value):
        try:
            return self.crypt.decrypt(str(value)[7:].encode()).decode()
        except InvalidToken:
            raise Problem("This account's key can't be opened, because the lock file in the data folder changed. Remove the account and add it again.")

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

    def name(self, pid):
        return (self.cfg["people"].get(pid) or {}).get("name") or "Someone"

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

    # -- accounts
    def accounts(self, owner=None):
        with self.lock:
            return [self._view(a) for a in self.settings()["accounts"] if owner is None or a.get("owner") == owner]

    def _view(self, a):
        u = self.usage(a)
        return {"id": a["id"], "owner": a.get("owner"), "owner_name": self.name(a.get("owner")), "name": a.get("name") or "Account",
                "tail": a.get("tail", ""), "registered": a.get("registered"), **u}

    def usage(self, a):
        m = month()
        ours = self.db.execute("SELECT COALESCE(SUM(cents),0) FROM usage WHERE credit=? AND month=?", (a.get("credit"), m)).fetchone()[0]
        other = int((a.get("elsewhere") or {}).get(m, 0))
        used = ours + other
        return {"used_cents": used, "left_cents": max(0, CREDIT - used), "elsewhere_cents": other, "ours_cents": ours,
                "lookups_left": max(0, (self.settings()["stop_at_cents"] - used) // PRICE), "month": m}

    def mine(self, owner, account_id):
        for a in self.settings()["accounts"]:
            if a["id"] == account_id and owner and a.get("owner") == owner:
                return a
        raise Problem("That isn't one of your accounts.")

    def keys(self, owner, account_id):
        with self.lock:
            a = self.mine(owner, account_id)
            return self._open(a["client_id"]), self._open(a["client_secret"])

    def add_account(self, owner, name, client_id, secret):
        credit = digest(client_id)[:24]
        with self.lock:
            if any(a.get("credit") == credit for a in self.settings()["accounts"]):
                raise Problem("That Tesla app is already on this site.")
            if sum(a.get("owner") == owner for a in self.cfg["accounts"]) >= 10:
                raise Problem("That's the most accounts one person can add.")
            a = {"id": "a" + secrets.token_hex(5), "owner": owner, "name": name[:40] or "My Tesla app", "client_id": self._lock(client_id),
                 "client_secret": self._lock(secret), "credit": credit, "tail": client_id[-4:]}
            self.cfg["accounts"].append(a)
            self.save()
            return a["id"]

    def remove_account(self, owner, account_id):
        with self.lock:
            self.cfg["accounts"].remove(self.mine(owner, account_id))
            self.save()

    def set_used(self, owner, account_id, cents):
        """What Tesla's own page says was used this month, so spending outside this site counts too."""
        with self.lock:
            a = self.mine(owner, account_id)
            u = self.usage(a)
            a["elsewhere"] = {u["month"]: max(0, int(cents) - u["ours_cents"])}
            self.save()

    def registered(self, owner, account_id, domain):
        with self.lock:
            self.mine(owner, account_id)["registered"] = {"domain": domain, "at": datetime.now().strftime("%Y-%m-%d")}
            self.save()

    # -- the public key Tesla reads, one for each address
    def tesla_key(self, domain, make=False):
        """The PEM for an address. An address without its own gets the only one there is, in case the proxy changed the name on the way."""
        with self.lock:
            keys = self.settings()["tesla_keys"]
            if domain in keys:
                return keys[domain]
            if not make:
                return next(iter(keys.values())) if len(keys) == 1 else None
            if len(keys) >= 50:
                raise Problem("This site already has keys for 50 addresses.")
            # The private half would only sign commands to a car. This site never sends any, so it's never saved.
            keys[domain] = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
            self.save()
            return keys[domain]

    # -- paid lookups
    def reserve(self, owner, account_id, vin):
        with self.lock:
            a = self.mine(owner, account_id)
            u = self.usage(a)
            if u["lookups_left"] < 1:
                raise Problem(f"{a['name']} has reached this site's monthly stop, which keeps it under Tesla's free $10. "
                              "It opens again next month, or you can pick another of your accounts.")
            cur = self.db.execute("INSERT INTO usage(credit,month,at,vin,cents,state) VALUES(?,?,?,?,?,'counted')",
                                  (a["credit"], u["month"], time.time(), vin, PRICE))
            self.db.commit()
            return cur.lastrowid

    def refund(self, row):
        with self.lock:
            self.db.execute("UPDATE usage SET cents=0, state='not charged' WHERE id=?", (row,))
            self.db.commit()

    # -- cars
    def car(self, vin):
        with self.lock:
            r = self.db.execute("SELECT * FROM cars WHERE vin=?", (vin,)).fetchone()
        return r and {"vin": vin, "record": json.loads(r["record"]), "at": r["at"], "by": self.name(r["person"]), "account": r["account"]}

    def cars(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM cars ORDER BY at DESC").fetchall()
        return [{"vin": r["vin"], "record": json.loads(r["record"]), "at": r["at"], "by": self.name(r["person"])} for r in rows]

    def save_car(self, vin, record, person, account):
        with self.lock:
            self.db.execute("INSERT INTO older(vin,record,at) SELECT vin,record,at FROM cars WHERE vin=?", (vin,))
            self.db.execute("INSERT OR REPLACE INTO cars(vin,record,at,person,account) VALUES(?,?,?,?,?)",
                            (vin, json.dumps(record), time.time(), person, account))
            self.db.commit()

    # -- Tesla's answers as they came, already cleaned
    def save_raw(self, vin, body):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO raw VALUES(?,?,?)", (vin, body, time.time()))
            self.db.commit()

    def raw(self, vin=None):
        with self.lock:
            rows = self.db.execute("SELECT * FROM raw" + (" WHERE vin=?" if vin else ""), (vin,) if vin else ()).fetchall()
        return [{"vin": r["vin"], "body": json.loads(r["body"]), "at": r["at"]} for r in rows]

    def save_answers(self, person, account, vin, rows, said):
        with self.lock:
            self.db.executemany("INSERT INTO answers(at,person,account,vin,step,status,body,said) VALUES(?,?,?,?,?,?,?,?)",
                                [(time.time(), person, account, vin, step, status, body, said) for step, status, body in rows])
            self.db.execute("DELETE FROM answers WHERE person=? AND id NOT IN (SELECT id FROM answers WHERE person=? ORDER BY id DESC LIMIT ?)", (person, person, ANSWERS))
            self.db.commit()

    def answers(self, person, vin=None, limit=ANSWERS):
        """Only this person's own, since an error can say something about their account."""
        with self.lock:
            rows = self.db.execute("SELECT * FROM answers WHERE person=? AND (? IS NULL OR vin=?) ORDER BY id DESC LIMIT ?", (person, vin, vin, limit)).fetchall()
        return [{"at": r["at"], "account": r["account"], "vin": r["vin"], "step": r["step"], "status": r["status"], "body": json.loads(r["body"]), "said": r["said"]} for r in rows]

    def fact(self, key, max_age, make):
        """A free public answer, kept so the same thing isn't asked again. None when it can't be had."""
        with self.lock:
            r = self.db.execute("SELECT * FROM facts WHERE key=?", (key,)).fetchone()
        if r and time.time() - r["at"] < max_age:
            return json.loads(r["body"])
        try:
            body = make()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return json.loads(r["body"]) if r else None
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO facts VALUES(?,?,?)", (key, json.dumps(body), time.time()))
            self.db.commit()
        return body

    # -- cars found in ads, kept apart from what Tesla's record says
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
