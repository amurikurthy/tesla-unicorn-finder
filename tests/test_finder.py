import base64
import hashlib
import http.client
import json
import os
import re
import sqlite3
import tempfile
import time
import unittest
import urllib.parse

from fakes import EARLY, GOOD, LATE, PLAIN, SUV, THREE, WANT
import main
import match as M
import store as S
import vin as V
import wants
from service import Service

ANN, BOB = "user:ann", "user:bob"


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.c, self.d = self.tmp.name + "/config", self.tmp.name + "/data"
        os.makedirs(self.c)
        self.write({"want": WANT, "web_port": 0})

    def write(self, cfg):
        with open(self.c + "/config.json", "w") as f:
            json.dump(cfg, f)

    def config(self):
        with open(self.c + "/config.json") as f:
            return json.load(f)

    def service(self):
        st = S.Store(self.c, self.d)
        self.addCleanup(st.db.close)
        st.person(ANN, "Ann", "ann@example.com")
        st.person(BOB, "Bob", "")
        return Service(st)


class Rules(Case):
    def test_vin(self):
        self.assertEqual(V.decode(GOOD)["year"], 2017)
        self.assertEqual(V.decode(SUV)["model"], "Model X")
        for bad in ("", "123", GOOD[:-1] + ("1" if GOOD[-1] != "1" else "2"), "1HGCM82633A004352", GOOD.replace("5", "O", 1)):
            with self.assertRaises(V.BadVin):
                V.decode(bad)

    def test_could_have_sc01(self):
        state = lambda v, **k: V.could_have_sc01(V.decode(v), **k)[0]
        self.assertEqual([state(GOOD), state(PLAIN), state(LATE), state(EARLY), state(SUV), state(THREE)], ["yes", "yes", "no", "yes", "yes", "no"])
        self.assertEqual((state(EARLY, trim="60"), state(EARLY, trim="40")), ("maybe", "maybe"))
        self.assertTrue(V.too_old_for_fsd(V.decode(EARLY)))

    def test_match_unknown_is_unknown(self):
        m = M.match(WANT, {}, GOOD)
        st = {c["key"]: c["state"] for c in m["checks"]}
        self.assertEqual([st[k] for k in ("free_supercharging", "fsd", "premium_connectivity", "computer", "price", "paint", "seats", "trim")], ["unknown"] * 8)
        self.assertEqual(m["level"], "good")

    def test_match_levels(self):
        ad = {"trim": "100D", "price": 24000, "miles": 50000, "paint": "Deep Blue", "interior": "Black"}
        self.assertEqual(M.match(WANT, ad, GOOD)["headline"], "Good match so far")
        self.assertEqual(M.match(WANT, ad, EARLY)["headline"], "Not a match: FSD, bought, Year")
        self.assertEqual({c["key"]: c["state"] for c in M.match(WANT, {**ad, "free_supercharging": True, "fsd": False}, GOOD)["checks"] if c["key"] in ("free_supercharging", "fsd")}, {"free_supercharging": "claimed", "fsd": "no"})
        self.assertEqual(M.match(WANT, {**ad, "trim": "P100D"}, GOOD)["level"], "no")
        self.assertEqual(M.match(WANT, {**ad, "price": 31000}, GOOD)["level"], "near")
        self.assertEqual(M.match(WANT, ad, LATE)["level"], "no")
        self.assertEqual({c["key"] for c in M.match({}, {}, GOOD)["checks"]}, set())
        st = lambda **k: {c["key"]: c["state"] for c in M.match(WANT, {**ad, **k}, GOOD)["checks"]}
        self.assertEqual([st(computer=x)["computer"] for x in ("HW1", "HW2", "HW2.5", "HW3", "Hardware 4", "AP 2.0")], ["no", "no", "yes", "yes", "yes", "no"])
        self.assertEqual([st(mcu=x)["mcu"] for x in ("MCU1", "MCU2")], ["maybe", "yes"])
        self.assertEqual([st(title_status=x)["title"] for x in ("Clean", "Rebuilt", "Salvage", "Not clean", "")], ["yes", "no", "no", "no", "unknown"])
        self.assertEqual([st(accidents=x)["accidents"] for x in ("None", "No accidents reported", "Front-end damage", "0")], ["yes", "yes", "no", "yes"])
        self.assertEqual([st(paint=x)["paint"] for x in ("Midnight Silver Metallic", "Silver", "Obsidian Black", "Red Multi-Coat")], ["yes", "unknown", "maybe", "no"])
        self.assertEqual(st(interior="Tan, black headliner")["seats"], "no")
        self.assertEqual(st(location="Honolulu, HI").get("place"), "no")

    def test_distance(self):
        self.assertAlmostEqual(M.distance("Springfield, IL", "Chicago, Illinois"), 178, delta=8)
        self.assertIsNone(M.distance("Springfield, IL", "Nowhereville, ZZ"))
        self.assertIsNone(M.distance("", "Chicago, IL"))
        self.assertEqual(M._town("St. Louis, MO"), M._town("Saint Louis, Missouri"))


class Found(Case):
    AD = {"vin": GOOD, "trim": "100D", "price": "$21,500", "miles": "58k", "paint": "Blue", "interior": "Black", "location": "Chicago, IL", "marketplace": "Craigslist",
          "link": "https://example.com/ad/1", "found": "2026-12-01", "seen": "2026-12-01", "call": "look it up", "why": "Right trim and color."}

    def test_add_update_and_price_history(self):
        sv = self.service()
        self.assertEqual(sv.save_found(self.AD, "Claude")[1], "added")
        self.assertEqual(sv.save_found({"vin": GOOD, "price": 19900, "seen": "2026-12-09", "marketplace": "eBay", "link": "https://example.com/ad/2"}, "Claude")[1], "updated")
        c = sv.found()[0]
        self.assertEqual((c["ad"]["price"], c["ad"]["miles"], c["ad"]["trim"], c["ad"]["found"], c["ad"]["seen"]), (19900, 58000, "100D", "2026-12-01", "2026-12-09"))
        self.assertEqual([p["price"] for p in c["prices"]], [21500, 19900])
        self.assertEqual([x["marketplace"] for x in c["ad"]["ads"]], ["Craigslist", "eBay"])
        self.assertAlmostEqual(c["miles_away"], 178, delta=8)

    def test_bad_vin_is_flagged_not_dropped(self):
        sv = self.service()
        wrong = GOOD[:-1] + ("1" if GOOD[-1] != "1" else "2")
        self.assertIn("check digit", sv.save_found({"vin": wrong}, "x")[2])
        self.assertTrue(sv.found()[0]["vin_problem"])

    def test_refuses_bad_links_and_values(self):
        sv = self.service()
        for bad in ({"link": "javascript:alert(1)"}, {"link": "data:text/html,x"}, {"price": "cheap"}, {"fsd": "yes"}, {"found": "yesterday"}, {"call": "buy it"}, {"miles": -5}):
            with self.assertRaises(S.Problem, msg=bad):
                sv.save_found({"vin": GOOD, **bad}, "x")

    def test_best_match_first_and_dismiss(self):
        sv = self.service()
        sv.save_found({"vin": THREE, "price": 9000}, "x"), sv.save_found({"vin": LATE}, "x"), sv.save_found(self.AD, "x")
        self.assertEqual(sv.found()[0]["vin"], GOOD)
        sv.store.dismiss(GOOD, True)
        sv.save_found(self.AD, "x")
        self.assertNotIn(GOOD, [c["vin"] for c in sv.found()])
        sv.save_found({"vin": GOOD, "dismissed": False}, "x")
        self.assertIn(GOOD, [c["vin"] for c in sv.found()])

    def test_collector_shape(self):
        sv = self.service()
        sv.save_found({"vin": GOOD, "trim": "100D", "price": 18000, "miles": 5, "exterior": "Blue", "interior": "Black", "city": "Chicago", "state": "IL", "seller": "A dealer", "url": "https://example.com/x", "listing_text": "One owner", "sold": False}, "x")
        ad = sv.found()[0]["ad"]
        self.assertEqual((ad["paint"], ad["location"], ad["link"], ad["note"]), ("Blue", "Chicago, IL", "https://example.com/x", "One owner"))

    def test_not_a_match_goes_to_the_bottom(self):
        sv = self.service()
        with self.assertRaisesRegex(S.Problem, "Say why"):
            sv.save_found({"vin": GOOD, "not_a_match": True}, "x")
        sv.save_found({"vin": GOOD, "not_a_match": True, "why": "Rebuilt title."}, "x"), sv.save_found({"vin": LATE}, "x")
        self.assertEqual([(c["vin"], c["match"]["headline"]) for c in sv.found()][1], (GOOD, "Not a match"))
        sv.save_found({"vin": GOOD, "not_a_match": False, "price": 9000}, "x")
        self.assertEqual(sv.found()[0]["vin"], GOOD)


class Wants(Case):
    def test_everyone_has_their_own_list(self):
        sv = self.service()
        st = sv.store
        self.assertEqual((st.want(ANN)["home"], st.want_from(ANN)), ("Springfield, IL", "file"))
        sv.save_found({"vin": SUV, "price": 9000, "location": "Denver, CO"}, "x"), sv.save_found({"vin": GOOD, "trim": "100D", "price": 15000, "location": "Denver, CO"}, "x")
        st.save_want(BOB, {"home": "Boulder, CO", "models": ["Model X"], "free_supercharging": False})
        self.assertEqual([sv.found(person=p)[0]["vin"] for p in (ANN, BOB)], [GOOD, SUV])
        self.assertLess(sv.found(person=BOB)[0]["miles_away"], 40)
        self.assertGreater(sv.found(person=ANN)[0]["miles_away"], 500)
        self.assertEqual((st.want_from(BOB), st.want_from(ANN)), ("own", "file"))
        sv = self.service()  # after a restart
        self.assertEqual((sv.store.want(BOB)["models"], sv.store.want(ANN)["models"]), (["Model X"], WANT["models"]))

    def test_a_new_site_has_no_list_yet(self):
        os.remove(self.c + "/config.json")
        sv = self.service()
        self.assertNotIn("want", json.load(open(self.c + "/config.json")))
        self.assertEqual((sv.store.want_from(ANN), sv.store.want(ANN)["free_supercharging"]), ("none", True))
        raw = json.load(open(self.c + "/config.json"))
        raw["want"] = sv.store.defaults["want"]  # as version 1.0 wrote it
        time.sleep(0.01)
        self.write(raw)
        self.assertEqual(sv.store.want_from(ANN), "none")

    def test_reading_the_form(self):
        now = S.merge(S.Store(self.c, self.d).defaults["want"], WANT)
        full = {"home": ["Springfield, IL"], "models": ["Model S"], "years": ["2016", "2017", "x"], "trims": ["90D"], "performance_cars": ["1"], "fsd_bought": ["1"], "computer": ["2.5"],
                "price": ["$20,000"], "price_top_car": ["25k"], "top_car_miles": ["60000"], "top_car_trims": ["100D"], "paint": ["blue"], "paint_maybe": ["blue", "black"], "seats": ["black"], "states_out": ["Alaska, hi"]}
        want, wrong = wants.read(full, now)
        self.assertEqual(wrong, [])
        self.assertEqual((want["years"], want["computers"], want["price"], want["price_top_car"], want["paint_maybe"], want["states_out"], want["free_supercharging"]),
                         ([2016, 2017], ["2.5", "3"] if wants.oldest(now["computers"]) == "2.5" else ["2.5", "3", "4"], 20000, 25000, ["black"], ["AK", "HI"], False))
        self.assertEqual(wants.read({}, now)[1], [])
        for bad, word in (({"home": ["Nowhereville, ZZ"]}, "town"), ({"price": ["cheap"]}, "number"), ({"states_out": ["Narnia"]}, "Narnia"), ({"price": ["20000"], "price_top_car": ["25000"]}, "mileage")):
            want, wrong = wants.read(bad, now)
            self.assertIn(word, wrong[0])

    def test_performance_cars_and_colors(self):
        level = lambda want, ad: {c["key"]: c["state"] for c in M.match(want, ad, GOOD)["checks"]}
        self.assertEqual(level({"performance_cars": False}, {"trim": "P100D"})["trim"], "no")
        self.assertEqual(level({"performance_cars": True, "trims": ["100D"]}, {"trim": "P100D"})["trim"], "yes")
        self.assertEqual(level({"performance_cars": True, "trims": ["75D"]}, {"trim": "P100D"})["trim"], "no")
        self.assertEqual(level({"paint_maybe": ["black"]}, {"paint": "Black"})["paint"], "maybe")


class Upgrades(Case):
    OLD = {"web_port": 0, "connector_port": 0, "stop_at_cents": 900, "my_own_note": "keep me", "connector": {"person": ANN, "key": "ab12", "seen": "2026-12-29"},
           "people": {ANN: {"name": "Ann", "email": ""}}, "preferences": {ANN: {"home": "Boulder, CO", "price": 17500}}, "tesla_keys": {"vin.example.com": "a public key"},
           "accounts": [{"id": "a1", "owner": ANN, "name": "Main", "client_id": "locked:one", "client_secret": "locked:two", "credit": "c", "tail": "-id1"}]}

    def version_one(self):
        """The folders as version 1 left them, with a found car, a looked-up car, a saved answer and a Tesla app."""
        self.write(self.OLD)
        os.makedirs(self.d)
        with open(self.d + "/secret.key", "w") as f:
            f.write("an-old-lock-key")
        db = S.upgrade(self.d + "/cars.db", S.STEPS[:2])
        db.execute("INSERT INTO found VALUES(?,?,?,1,1,0)", (GOOD, json.dumps({"price": 19000, "found": "2026-12-01", "seen": "2026-12-02", "ads": []}), "Claude"))
        db.execute("INSERT INTO found VALUES(?,?,?,1,1,1)", (SUV, json.dumps({"found": "2026-12-01", "seen": "2026-12-02", "ads": []}), "Claude"))
        db.execute("INSERT INTO prices VALUES(?,'2026-12-01',21000)", (GOOD,)), db.execute("INSERT INTO prices VALUES(?,'2026-12-02',19000)", (GOOD,))
        db.execute("INSERT INTO cars VALUES(?,'{}',1,?,'Main')", (PLAIN, ANN))
        db.execute("INSERT INTO answers(at,person,account,vin,step,status,body,said) VALUES(1,?,'Main',?,'lookup',403,'null','x')", (ANN, GOOD))
        db.commit(), db.close()

    def test_from_version_one(self):
        self.version_one()
        st = S.Store(self.c, self.d)
        self.addCleanup(st.db.close)
        sv = Service(st)
        self.assertEqual([(c["vin"], c["ad"]["price"], [p["price"] for p in c["prices"]]) for c in sv.found(person=ANN)], [(GOOD, 19000, [21000, 19000])])
        self.assertEqual([c["vin"] for c in sv.found(dismissed=True)], [SUV])
        self.assertEqual((st.want(ANN)["home"], st.want(ANN)["price"], st.connector()), ("Boulder, CO", 17500, self.OLD["connector"]))
        self.assertEqual(self.config(), {k: v for k, v in self.OLD.items() if k not in S.GONE})  # the keys are gone from the file, and nothing else is
        self.assertEqual({r[0] for r in st.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}, {"found", "prices"})
        copy = [f for f in os.listdir(self.d) if ".before-3-" in f]
        self.assertEqual(len(copy), 1)
        old = sqlite3.connect(f"{self.d}/{copy[0]}")
        self.assertEqual(old.execute("SELECT vin FROM cars").fetchall(), [(PLAIN,)])
        old.close()
        for p in (self.c + "/config.json", self.d + "/secret.key", self.d + "/cars.db"):
            self.assertEqual(os.stat(p).st_mode & 0o077 if "secret" not in p else 0, 0, p)

    def test_a_config_with_a_mistake_is_left_alone(self):
        self.version_one()
        with open(self.c + "/config.json", "w") as f:
            f.write('{"accounts": [1], ')
        with self.assertRaisesRegex(S.CantStart, "mistake"):
            S.Store(self.c, self.d)
        self.assertEqual(open(self.c + "/config.json").read(), '{"accounts": [1], ')
        self.assertEqual([f for f in os.listdir(self.d) if "before" in f], [])

    def test_older_data_is_copied_then_upgraded(self):
        sv = self.service()
        sv.save_found({"vin": PLAIN}, "x")
        sv.store.db.close()
        db = S.upgrade(self.d + "/cars.db", S.STEPS + ["ALTER TABLE found ADD COLUMN stars INTEGER"])
        self.assertEqual(db.execute("SELECT vin, stars FROM found").fetchall()[0][:], (PLAIN, None))
        db.close()
        self.assertEqual(len([f for f in os.listdir(self.d) if ".before-" in f]), 1)
        with self.assertRaisesRegex(S.CantStart, "newer version"):
            S.upgrade(self.d + "/cars.db")

    def test_failed_upgrade_changes_nothing(self):
        sv = self.service()
        sv.save_found({"vin": GOOD}, "x")
        sv.store.db.close()
        with self.assertRaisesRegex(S.CantStart, "left exactly as they were"):
            S.upgrade(self.d + "/cars.db", S.STEPS + ["DELETE FROM found; ALTER TABLE nothing ADD COLUMN x"])
        db = S.upgrade(self.d + "/cars.db")
        self.assertEqual(db.execute("SELECT vin FROM found").fetchone()[0], GOOD)
        db.close()

    def test_old_config_gets_new_settings_and_is_never_rewritten(self):
        self.write({"want": {"home": "Springfield, IL", "price": 15000}, "my_own_note": "keep me"})
        sv = self.service()
        self.assertEqual(sv.store.settings()["want"]["models"], ["Model S", "Model X"])
        sv.store.set_connector(ANN)
        raw = json.load(open(self.c + "/config.json"))
        self.assertEqual((raw["my_own_note"], raw["want"]), ("keep me", {"home": "Springfield, IL", "price": 15000}))
        raw["want"]["price"] = 12345
        time.sleep(0.01)
        self.write(raw)
        self.assertEqual(sv.store.settings()["want"]["price"], 12345)
        time.sleep(0.01)
        open(self.c + "/config.json", "w").write("{ oops")
        self.assertEqual(sv.store.settings()["want"]["price"], 12345)
        self.assertIn("mistake", sv.store.trouble)
        with self.assertRaises(S.Problem):
            sv.store.set_connector(ANN)
        self.assertEqual(open(self.c + "/config.json").read(), "{ oops")

    def test_restart_keeps_everything(self):
        sv = self.service()
        sv.save_found({"vin": PLAIN, "price": 5}, "x"), sv.store.set_connector(ANN, "k", "2026-01-01")
        token = sv.store.csrf(ANN)
        sv.store.db.close()
        sv = self.service()
        self.assertEqual((len(sv.found()), sv.store.connector()["key"], sv.store.csrf(ANN)), (1, "k", token))


class Site(Case):
    KEY = "Basic " + base64.b64encode(b"claude:a-long-random-password").decode()

    def setUp(self):
        super().setUp()
        self.log = []
        main.log = self.log.append
        self.start()

    def start(self):
        self.web = main.start(self.c, self.d)
        self.addCleanup(lambda x=self.web: x.shutdown() or x.server_close())

    def ask(self, method, path, form=None, who="Ann", js=None, server=None, **headers):
        srv = server or self.web
        h = {k.replace("_", "-"): v for k, v in headers.items()}
        if who:
            h["Remote-User"] = who
        body = None
        if form is not None:
            body, h["Content-Type"] = urllib.parse.urlencode(form), "application/x-www-form-urlencoded"
        if js is not None:
            body, h["Content-Type"] = json.dumps(js), "application/json"
        c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
        c.request(method, path, body, h)
        r = c.getresponse()
        out = r.status, r.read().decode(), r.headers
        c.close()
        return out

    def csrf(self, who="Ann"):
        return re.search(r'name="csrf" value="([^"]+)"', self.ask("GET", "/preferences", who=who)[1])[1]

    def rpc(self, method, params=None, key=KEY, **h):
        st, body, _ = self.ask("POST", "/mcp", js={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, who=None, **({"Authorization": key} if key else {}), **h)
        return st, json.loads(body) if body else None

    def tool(self, name, **args):
        st, b = self.rpc("tools/call", {"name": name, "arguments": args})
        self.assertEqual(st, 200, b)
        return json.loads(b["result"]["content"][0]["text"])

    def let_in(self, who="Ann", do="on"):
        return self.ask("POST", "/connector", {"csrf": self.csrf(who), "do": do}, who=who)

    def save(self, **car):
        return self.web.RequestHandlerClass.svc.save_found({"vin": GOOD, **car}, "x")

    def test_nobody_gets_in_without_a_login(self):
        for path in ("/", "/preferences", "/connector", "/api/found", "/.well-known/appspecific/com.tesla.3p.public-key.pem"):
            self.assertEqual(self.ask("GET", path, who=None)[0], 401, path)
        self.assertEqual(self.ask("POST", "/dismiss", {"vin": GOOD}, who=None)[0], 401)
        c = http.client.HTTPConnection("127.0.0.1", self.web.server_port)
        c.putrequest("GET", "/")
        c.putheader("Remote-User", "ann"), c.putheader("Remote-User", "bob")
        c.endheaders()
        self.assertEqual(c.getresponse().status, 401)
        c.close()
        self.assertEqual(self.ask("GET", "/healthz", who=None)[0], 200)

    def test_odd_paths_are_refused(self):
        for path in ("/mcp%2f..%2faccounts", "/..%2faccounts", "/static/../main.py", "//accounts", "/car/%2e%2e/x", "/static/..%5cmain.py"):
            self.assertEqual(self.ask("GET", path)[0], 400, path)

    def test_vin_is_there_to_copy(self):
        self.save(marketplace="Facebook", link="https://example.com/a")
        page = self.ask("GET", "/")[1]
        self.assertIn(f'<span class="vin" id="v{GOOD}">{GOOD}</span><button type="button" data-copy="v{GOOD}">Copy VIN</button>', page)
        self.assertIn('href="https://sc01check.com/" target="_blank" rel="noopener noreferrer">Open SC01 Check</a>', page)
        self.save(vin="BAD1234567")
        row = next(a for a in self.ask("GET", "/")[1].split("<article") if "BAD1234567" in a)
        self.assertIn("This VIN can't be right", row)
        self.assertNotIn("sc01check", row)

    def test_nothing_of_the_tesla_lookups_is_left(self):
        self.save()
        for path in ("/accounts", "/cars", "/car/" + GOOD, "/answers", "/raw/" + GOOD, "/api/me", "/api/cars", "/.well-known/appspecific/com.tesla.3p.public-key.pem"):
            self.assertEqual(self.ask("GET", path)[0], 404, path)
        for path in ("/lookup", "/try-options", "/accounts/add", "/accounts/register", "/api/lookup"):
            self.assertEqual(self.ask("POST", path, {"csrf": self.csrf(), "vin": GOOD})[0], 404, path)
        app = os.path.dirname(main.__file__)
        for name in os.listdir(app):
            if name.endswith(".py"):
                with open(os.path.join(app, name), encoding="utf-8") as f:
                    text = f.read()
                self.assertNotRegex(text, r"urlopen|client_secret|fleet-api|import requests", name) if name != "main.py" else self.assertEqual(text.count("urlopen"), 1)  # its own health check

    def test_button_to_the_ad(self):
        svc = self.web.RequestHandlerClass.svc
        svc.save_found({"vin": GOOD, "marketplace": "Facebook", "link": "https://example.com/a?b=1&c=2"}, "x"), svc.save_found({"vin": SUV, "link": "https://www.cars.example/9", "marketplace": "Dealer site"}, "x")
        svc.save_found({"vin": PLAIN, "marketplace": "Craigslist"}, "x")
        page = self.ask("GET", "/")[1]
        self.assertIn('href="https://example.com/a?b=1&amp;c=2" target="_blank" rel="noopener noreferrer nofollow">Open on Facebook</a>', page)
        self.assertIn("Open on cars.example</a>", page)
        self.assertNotIn("Open on Craigslist", page)

    def test_dark_and_three_colors(self):
        svc = self.web.RequestHandlerClass.svc
        svc.save_found({"vin": PLAIN, "title_status": "Rebuilt"}, "x")
        st, page, head = self.ask("GET", "/")
        digest = base64.b64encode(hashlib.sha256(re.search("<style>(.*?)</style>", page)[1].encode()).digest()).decode()
        self.assertIn(f"'sha256-{digest}'", head["Content-Security-Policy"])
        for look, label in (("warn", "Title"), ("unk", "FSD, bought"), ("good", "Year")):
            self.assertRegex(page, f'<li class="{look}">.{{0,400}}?<b>{label}')
        self.assertIn("background:#111719", self.ask("GET", "/", who=None)[1])

    def test_preferences_page(self):
        self.assertNotIn("What are you looking for?", self.ask("GET", "/")[1])  # a list in the config file counts
        page = self.ask("GET", "/preferences")[1]
        for on in ('name="models" value="Model S" checked', 'name="years" value="2016" checked', 'value="Springfield, IL"', "comes from the site's config file"):
            self.assertIn(on, page)
        r = self.ask("POST", "/preferences", {"csrf": self.csrf(), "home": "Atlantis", "models": "Model X", "price": "18500"})
        self.assertEqual(r[0], 400)
        for kept in ("Atlantis", 'value="18500"', 'value="Model X" checked', "Nothing was saved yet"):
            self.assertIn(kept, r[1])
        r = self.ask("POST", "/preferences", {"csrf": self.csrf(), "home": "Boulder, CO", "models": "Model X", "price": "18500"})
        self.assertEqual((r[0], r[2]["Location"]), (303, "/"))
        self.assertIn('value="Boulder, CO"', self.ask("GET", "/preferences")[1])
        self.assertIn('value="Springfield, IL"', self.ask("GET", "/preferences", who="Bob")[1])
        self.assertEqual(self.ask("POST", "/preferences", {"csrf": self.csrf("Bob"), "home": "Reno, NV"})[2]["Location"], "/")
        self.assertIn('value="Boulder, CO"', self.ask("GET", "/preferences")[1])
        self.assertEqual(self.ask("GET", "/preferences", who=None)[0], 401)
        x = '"><script>alert(1)</script>'
        self.assertNotIn("<script>alert", self.ask("POST", "/preferences", {"csrf": self.csrf(), "home": x, "states_out": x, "price": x[:12]})[1])

    def test_a_message_shows_once(self):
        r = self.ask("POST", "/preferences", {"csrf": self.csrf(), "price": "18500"})
        sent = r[2]["Set-Cookie"]
        st, page, head = self.ask("GET", "/", Cookie=sent.split(";")[0])
        self.assertIn("Saved. Cars are ranked", page)
        self.assertRegex(head["Set-Cookie"], "^say=; Path=/; Max-Age=0")
        self.assertEqual(sent.split("; ")[1], "Path=/")  # the same path, or the browser would keep the old one
        st, page, head = self.ask("GET", "/preferences", Cookie="say=")
        self.assertNotIn("Saved. Cars are ranked", page)
        self.assertIsNone(head["Set-Cookie"])

    def test_first_visit_points_to_preferences(self):
        os.remove(self.c + "/config.json")
        with open(self.c + "/config.json", "w") as f:
            json.dump({"web_port": 0}, f)
        self.start()
        self.assertIn('href="/preferences">Set your preferences', self.ask("GET", "/")[1])
        self.ask("POST", "/preferences", {"csrf": self.csrf(), "models": "Model S"})
        self.assertNotIn("What are you looking for?", self.ask("GET", "/")[1])

    def test_connector_uses_its_persons_list(self):
        self.let_in()
        self.ask("POST", "/preferences", {"csrf": self.csrf(), "home": "Boulder, CO", "models": "Model S"})
        self.tool("save_found_cars", cars=[{"vin": GOOD, "location": "Denver, CO"}])
        out = self.tool("list_found_cars")
        self.assertEqual((out["want_list"]["home"], out["cars"][0]["home"]), ("Boulder, CO", "Boulder, CO"))

    def test_dismiss_and_bring_back(self):
        self.save()
        self.ask("POST", "/dismiss", {"csrf": self.csrf(), "vin": GOOD, "on": "1"})
        self.assertNotIn(GOOD, self.ask("GET", "/")[1])
        self.assertIn(GOOD, self.ask("GET", "/?dismissed=1")[1])
        self.ask("POST", "/dismiss", {"csrf": self.csrf(), "vin": GOOD, "on": "0"})
        self.assertEqual([c["vin"] for c in json.loads(self.ask("GET", "/api/found")[1])["cars"]], [GOOD])

    def test_forms_from_elsewhere_are_refused(self):
        self.save()
        for h in ({"Origin": "https://evil.example"}, {"Sec_Fetch_Site": "cross-site"}):
            self.assertEqual(self.ask("POST", "/dismiss", {"vin": GOOD, "on": "1", "csrf": self.csrf()}, **h)[0], 403)
        self.ask("POST", "/dismiss", {"vin": GOOD, "on": "1", "csrf": self.csrf("Bob")})
        self.assertIn(GOOD, self.ask("GET", "/")[1])

    def test_hostile_ad_text(self):
        x = '"><script>alert(1)</script>'
        svc = self.web.RequestHandlerClass.svc
        svc.save_found({"vin": GOOD, "trim": x, "paint": x, "note": x, "seller": x, "marketplace": x, "why": x, "location": x, "link": 'https://example.com/"onmouseover="x'}, x)
        for path in ("/", "/?dismissed=1"):
            page = self.ask("GET", path)[1]
            self.assertNotIn("<script>alert", page)
            self.assertNotIn('"onmouseover=', page)
        self.assertIn("default-src 'none'", self.ask("GET", "/")[2]["Content-Security-Policy"])

    def test_connector(self):
        self.assertEqual(self.rpc("ping", key=None)[0], 401)
        self.assertEqual(self.rpc("ping")[0], 403)
        self.assertEqual(self.let_in()[2]["Location"], "/connector")
        self.assertIn("waiting for Claude", self.ask("GET", "/connector")[1])
        st, b = self.rpc("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual((st, b["result"]["protocolVersion"]), (200, "2025-06-18"))
        self.assertIn("only for the key it first saw", self.ask("GET", "/connector")[1])
        self.assertIn("in use by someone else", self.ask("GET", "/connector", who="Bob")[1])
        self.assertEqual(self.rpc("ping", key="Basic " + "A" * 40)[0], 403)
        self.assertEqual(self.rpc("ping", Origin="https://evil.example")[0], 403)
        self.assertEqual([t["name"] for t in self.rpc("tools/list")[1]["result"]["tools"]], ["save_found_cars", "list_found_cars"])
        out = self.tool("save_found_cars", cars=[{"vin": GOOD, "price": 19000, "location": "Chicago, IL", "call": "look it up", "why": "Good."}, {"vin": "BAD123"}, {"price": 1}])
        self.assertEqual((out["added"], len(out["flagged"]), len(out["not_saved"])), ([GOOD, "BAD123"], 1, 1))
        self.assertEqual((self.tool("list_found_cars")["count"], self.tool("list_found_cars", vin=GOOD)["cars"][0]["match"]["level"]), (2, "good"))
        text = open(self.c + "/config.json").read()
        for never in ("a-long-random", "Y2xhdWRl"):
            self.assertNotIn(never, text)
        self.start()  # a restart, as an update does
        self.assertEqual(self.rpc("ping")[0], 200)
        self.let_in(who="Bob")
        self.assertEqual(self.rpc("ping")[0], 200)  # nobody else can take it over
        self.let_in(do="renew")
        self.assertEqual((self.rpc("ping", key="Basic " + "B" * 40)[0], self.rpc("ping")[0]), (200, 403))
        self.let_in(do="off")
        self.assertEqual(self.rpc("ping", key="Basic " + "B" * 40)[0], 403)

    def test_the_key_opens_nothing_but_mcp(self):
        """One address holds both, and the proxy lets the key through to every path. So a page asked for with any key is refused, whoever it says it is."""
        self.save()
        self.let_in()
        self.assertEqual(self.rpc("ping")[0], 200)
        people = self.config()["people"]
        for auth in (self.KEY, "Basic x", "Bearer x", ""):
            for who in ("Ann", "Mallory", None):
                for path in ("/", "/preferences", "/connector", "/api/found", "/nothing", "/mcp/"):
                    st, page, _ = self.ask("GET", path, who=who, Authorization=auth)
                    self.assertEqual((st, GOOD in page), (403, False), (auth, who, path))
                for path in ("/dismiss", "/preferences", "/connector"):
                    self.assertEqual(self.ask("POST", path, {"csrf": self.csrf(), "vin": GOOD, "on": "1", "do": "off"}, who=who, Authorization=auth)[0], 403)
        self.assertEqual(self.config()["people"], people)
        self.assertEqual(self.rpc("ping")[0], 200)

    def test_mcp_goes_by_its_key_only(self):
        self.let_in()
        js = {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}}
        self.assertEqual(self.ask("POST", "/mcp", js=js)[0], 401)  # signed in as the right person, but no key
        self.assertIsNone(self.config()["connector"]["key"])
        self.assertEqual(self.ask("POST", "/mcp", js=js, who="Bob", Authorization="Basic " + "C" * 40)[0], 403)  # nor can someone signed in plant a key of their own
        self.assertIsNone(self.config()["connector"]["key"])
        self.assertEqual(self.rpc("ping")[0], 200)
        self.assertNotIn("Bob", json.dumps(self.config()["people"]))
        self.assertEqual(self.ask("POST", "/mcp", js=js, who="Bob", Authorization=self.KEY)[0], 200)
        self.assertNotIn("Bob", json.dumps(self.config()["people"]))  # a name sent along changes nothing
        self.assertEqual([self.ask(m, "/mcp", who=None)[0] for m in ("GET", "DELETE")], [405, 405])

    def test_cant_start_says_so(self):
        self.write({"web_port": 0})
        db = sqlite3.connect(self.d + "/cars.db")
        db.execute("PRAGMA user_version=99"), db.commit(), db.close()
        web = main.start(self.c, self.d)
        self.addCleanup(lambda: web.shutdown() or web.server_close())
        st, body, _ = self.ask("GET", "/", server=web)
        self.assertEqual(st, 503)
        self.assertIn("newer version", body)
        self.assertEqual(self.ask("POST", "/mcp", js={}, server=web)[0], 503)


if __name__ == "__main__":
    unittest.main()
