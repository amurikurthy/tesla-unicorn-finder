import base64
import hashlib
import http.client
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.parse

from fakes import EARLY, GOOD, LATE, PLAIN, RECORDS, SUV, THREE, WANT, Fake
import codes
import main
import match as M
import raw
import report as R
import store as S
import tesla as T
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
        self.write({"want": WANT, "web_port": 0, "connector_port": 0})
        self.fake = Fake()

    def write(self, cfg):
        with open(self.c + "/config.json", "w") as f:
            json.dump(cfg, f)

    def service(self):
        st = S.Store(self.c, self.d)
        self.addCleanup(st.db.close)
        st.person(ANN, "Ann", "ann@example.com")
        st.person(BOB, "Bob", "")
        return Service(st, self.fake)

    def ready(self):
        sv = self.service()
        sv.add_account(ANN, "Main", "ann-client-id", "ann-secret-1"), sv.add_account(BOB, "Bob's", "bob-client-id", "bob-secret-1")
        return sv, sv.store.accounts(ANN)[0]["id"], sv.store.accounts(BOB)[0]["id"]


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

    def test_codes(self):
        for code, group in (("SC01", 0), ("APPF", 1), ("CPF1", 2), ("BTX6", 3), ("MI01", 4), ("PPSB", 5), ("WTAS", 6), ("INBPB", 7), ("SU01", 8), ("QQQQQ", 9), ("DV4W", 3), ("W38B", 6), ("PX01", 3)):
            self.assertEqual(codes.group(code), codes.ORDER[group], code)

    def test_verdicts(self):
        v = {x["key"]: (x["status"], x["code"]) for x in R.verdicts(RECORDS[GOOD])}
        self.assertEqual(v, {"supercharging": ("yes", "SC01"), "fsd": ("yes", "APF2"), "connectivity": ("yes", "CPF1"), "computer": ("info", "APH4")})
        v = {x["key"]: x["status"] for x in R.verdicts(RECORDS[PLAIN])}
        self.assertEqual(v, {"supercharging": "no", "fsd": "no", "connectivity": "no", "computer": "info"})
        self.assertEqual({x["status"] for x in R.verdicts({})}, {"unknown"})
        self.assertEqual(R.verdicts({"equipmentPrice": [{"code": "$SC05"}]})[0]["status"], "no")
        self.assertEqual(R.verdicts({"equipmentPrice": [{"code": "$APPF"}, {"code": "$APFB"}]})[1]["status"], "unknown")

    def test_every_field_shows(self):
        rec = {**{k: "Sample" for k in R.FIELDS}, "vin": GOOD, "equipmentPrice": RECORDS[GOOD]["equipmentPrice"], "productionDate": "2016-12-28", "totalPrice": 100000, "batteryRangeInKm": 500}
        labels = [k for k, _ in R.report(GOOD, rec)["facts"]]
        self.assertEqual(len(labels), 24)

    def test_pictures(self):
        url = lambda v: {p["view"]: p["url"] for p in R.report(v, RECORDS[v])["pictures"]}
        self.assertEqual(list(url(GOOD)), ["Front", "Side", "Rear", "Interior"])
        self.assertIn("$MI01", url(GOOD)["Front"])
        self.assertNotIn("Rear", url(EARLY))
        self.assertNotIn("MI0", url(EARLY)["Front"])
        self.assertNotIn("Interior", url(SUV))
        self.assertEqual(R.report(PLAIN, RECORDS[PLAIN])["guessed"], ["paint", "wheels", "interior", "roof"])

    def test_match_unknown_is_unknown(self):
        m = M.match(WANT, {}, GOOD, None)
        st = {c["key"]: c["state"] for c in m["checks"]}
        self.assertEqual([st[k] for k in ("supercharging", "fsd", "connectivity", "computer", "price", "paint", "seats", "trim")], ["unknown"] * 8)
        self.assertEqual(m["level"], "good")

    def test_match_levels(self):
        ad = {"trim": "100D", "price": 24000, "miles": 50000, "paint": "Deep Blue", "interior": "Black"}
        self.assertEqual(M.match(WANT, {**ad, "title_status": "Clean", "accidents": "None"}, GOOD, R.report(GOOD, RECORDS[GOOD]))["headline"], "Checks out on everything you want")
        self.assertEqual(M.match(WANT, ad, PLAIN, R.report(PLAIN, RECORDS[PLAIN]))["level"], "no")
        self.assertEqual(M.match(WANT, {**ad, "trim": "P100D"}, GOOD, None)["level"], "no")
        self.assertEqual(M.match(WANT, {**ad, "price": 31000}, GOOD, None)["level"], "near")
        self.assertEqual(M.match(WANT, ad, LATE, None)["level"], "no")
        self.assertEqual({c["key"] for c in M.match({}, {}, GOOD, None)["checks"]}, set())
        st = lambda **k: {c["key"]: c["state"] for c in M.match(WANT, {**ad, **k}, GOOD, None)["checks"]}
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


class Money(Case):
    def test_saved_car_is_free_for_everyone(self):
        sv, a, b = self.ready()
        rep, charged = sv.lookup(ANN, GOOD, a)
        self.assertTrue(charged)
        self.assertEqual(sv.lookup(BOB, GOOD, b)[1], False)
        self.assertEqual(sv.lookup("user:new", GOOD)[1], False)
        self.assertEqual(self.fake.specs(), 1)
        self.assertEqual(sv.store.accounts(ANN)[0]["left_cents"], 990)
        self.assertEqual(sv.store.accounts(BOB)[0]["left_cents"], 1000)
        self.assertNotIn("must never be stored", open(self.d + "/cars.db", "rb").read().decode("latin-1"))

    def test_same_vin_at_once_is_one_charge(self):
        sv, a, b = self.ready()
        self.fake.hold = lambda: time.sleep(0.2)
        got = []
        ts = [threading.Thread(target=lambda p=p, x=x: got.append(sv.lookup(p, GOOD, x)[1])) for p, x in ((ANN, a), (BOB, b)) * 4]
        [t.start() for t in ts], [t.join() for t in ts]
        self.assertEqual((self.fake.specs(), sum(got), len(got)), (1, 1, 8))

    def test_only_your_own_account(self):
        sv, a, b = self.ready()
        for fn in (lambda: sv.lookup(ANN, GOOD, b), lambda: sv.remove_account(ANN, b), lambda: sv.store.set_used(ANN, b, 0), lambda: sv.lookup("user:eve", GOOD, a), lambda: sv.lookup(ANN, GOOD)):
            with self.assertRaises(S.Problem):
                fn()
        self.assertEqual(self.fake.specs(), 0)

    def test_stops_before_ten_dollars(self):
        sv, a, _ = self.ready()
        sv.store.set_used(ANN, a, 890)
        sv.lookup(ANN, GOOD, a)
        with self.assertRaisesRegex(S.Problem, "monthly stop"):
            sv.lookup(ANN, PLAIN, a)
        self.assertEqual(self.fake.specs(), 1)
        self.write({**json.load(open(self.c + "/config.json")), "stop_at_cents": 5000})
        self.assertEqual(sv.store.settings()["stop_at_cents"], 990)

    def test_removing_and_adding_again_keeps_the_count(self):
        sv, a, _ = self.ready()
        sv.lookup(ANN, GOOD, a)
        with self.assertRaisesRegex(S.Problem, "already"):
            sv.add_account(BOB, "x", "ann-client-id", "whatever-1")
        sv.remove_account(ANN, a)
        sv.add_account(ANN, "Again", "ann-client-id", "ann-secret-1")
        self.assertEqual(sv.store.accounts(ANN)[0]["left_cents"], 990)

    def test_errors(self):
        sv, a, _ = self.ready()
        for mode, left in ((404, 1000), (403, 1000), (412, 1000), (429, 1000), (500, 990), ("timeout", 980)):
            self.fake.mode[GOOD] = mode
            with self.assertRaises(S.Problem):
                sv.lookup(ANN, GOOD, a)
            self.assertEqual(sv.store.accounts(ANN)[0]["left_cents"], left, mode)
        self.fake.bad_ids.add("wrong-client-id")
        with self.assertRaisesRegex(S.Problem, "wasn't added"):
            sv.add_account(ANN, "x", "wrong-client-id", "secret-secret")

    def test_fresh_pull_keeps_the_old_record(self):
        sv, a, _ = self.ready()
        sv.lookup(ANN, GOOD, a)
        self.assertTrue(sv.lookup(ANN, GOOD, a, fresh=True)[1])
        self.assertEqual(sv.store.db.execute("SELECT COUNT(*) FROM older").fetchone()[0], 1)

    def test_keys_are_locked_on_disk(self):
        sv, a, _ = self.ready()
        text = open(self.c + "/config.json").read()
        for secret in ("ann-client-id", "ann-secret-1", "bob-secret-1"):
            self.assertNotIn(secret, text)
        self.assertEqual(sv.store.keys(ANN, a), ("ann-client-id", "ann-secret-1"))
        for p in (self.c + "/config.json", self.d + "/secret.key", self.d + "/cars.db"):
            self.assertEqual(os.stat(p).st_mode & 0o077, 0, p)

    def test_key_typed_into_the_file_is_locked(self):
        cfg = {"want": WANT, "accounts": [{"owner": ANN, "name": "Typed", "client_id": "typed-client", "client_secret": "typed-secret"}]}
        self.write(cfg)
        sv = self.service()
        self.assertNotIn("typed-secret", open(self.c + "/config.json").read())
        self.assertEqual(sv.store.keys(ANN, sv.store.accounts(ANN)[0]["id"])[1], "typed-secret")


class Found(Case):
    AD = {"vin": GOOD, "trim": "100D", "price": "$21,500", "miles": "58k", "paint": "Blue", "interior": "Black", "location": "Chicago, IL", "marketplace": "Craigslist",
          "link": "https://example.com/ad/1", "found": "2026-12-01", "seen": "2026-12-01", "call": "look it up", "why": "Right trim and color."}

    def test_add_update_and_price_history(self):
        sv, a, _ = self.ready()
        self.assertEqual(sv.save_found(self.AD, "Claude")[1], "added")
        self.assertEqual(sv.save_found({"vin": GOOD, "price": 19900, "seen": "2026-12-09", "marketplace": "eBay", "link": "https://example.com/ad/2"}, "Claude")[1], "updated")
        c = sv.found()[0]
        self.assertEqual((c["ad"]["price"], c["ad"]["miles"], c["ad"]["trim"], c["ad"]["found"], c["ad"]["seen"]), (19900, 58000, "100D", "2026-12-01", "2026-12-09"))
        self.assertEqual([p["price"] for p in c["prices"]], [21500, 19900])
        self.assertEqual([x["marketplace"] for x in c["ad"]["ads"]], ["Craigslist", "eBay"])
        self.assertAlmostEqual(c["miles_away"], 178, delta=8)
        self.assertEqual(self.fake.specs(), 0)

    def test_bad_vin_is_flagged_not_dropped(self):
        sv, *_ = self.ready()
        wrong = GOOD[:-1] + ("1" if GOOD[-1] != "1" else "2")
        self.assertIn("check digit", sv.save_found({"vin": wrong}, "x")[2])
        self.assertTrue(sv.found()[0]["vin_problem"])

    def test_refuses_bad_links_and_values(self):
        sv, *_ = self.ready()
        for bad in ({"link": "javascript:alert(1)"}, {"link": "data:text/html,x"}, {"price": "cheap"}, {"fsd": "yes"}, {"found": "yesterday"}, {"call": "buy it"}, {"miles": -5}):
            with self.assertRaises(S.Problem, msg=bad):
                sv.save_found({"vin": GOOD, **bad}, "x")

    def test_finds_and_differences(self):
        sv, a, _ = self.ready()
        sv.save_found({**self.AD, "computer": "HW2.5", "trim": "90D", "premium_connectivity": True}, "x")
        sv.lookup(ANN, GOOD, a)
        c = sv.found()[0]
        self.assertEqual([(n["kind"], n["key"]) for n in c["notes"]], [("find", "supercharging"), ("find", "fsd"), ("differs", "trim"), ("differs", "Autopilot computer")])
        self.assertEqual(c["ad"]["trim"], "90D")
        sv.save_found({"vin": PLAIN, "free_supercharging": True}, "x")
        sv.lookup(ANN, PLAIN, a)
        self.assertEqual([n["kind"] for n in sv.found(PLAIN)[0]["notes"]], ["differs"])

    def test_best_match_first_and_dismiss(self):
        sv, *_ = self.ready()
        sv.save_found({"vin": THREE, "price": 9000}, "x"), sv.save_found({"vin": LATE}, "x"), sv.save_found(self.AD, "x")
        self.assertEqual(sv.found()[0]["vin"], GOOD)
        sv.store.dismiss(GOOD, True)
        sv.save_found(self.AD, "x")
        self.assertNotIn(GOOD, [c["vin"] for c in sv.found()])
        sv.save_found({"vin": GOOD, "dismissed": False}, "x")
        self.assertIn(GOOD, [c["vin"] for c in sv.found()])

    def test_collector_shape(self):
        sv, *_ = self.ready()
        sv.save_found({"vin": GOOD, "trim": "100D", "price": 18000, "miles": 5, "exterior": "Blue", "interior": "Black", "city": "Chicago", "state": "IL", "seller": "A dealer", "url": "https://example.com/x", "listing_text": "One owner", "sold": False}, "x")
        ad = sv.found()[0]["ad"]
        self.assertEqual((ad["paint"], ad["location"], ad["link"], ad["note"]), ("Blue", "Chicago, IL", "https://example.com/x", "One owner"))


    def test_not_a_match_goes_to_the_bottom(self):
        sv, *_ = self.ready()
        with self.assertRaisesRegex(S.Problem, "Say why"):
            sv.save_found({"vin": GOOD, "not_a_match": True}, "x")
        sv.save_found({"vin": GOOD, "not_a_match": True, "why": "Rebuilt title."}, "x"), sv.save_found({"vin": LATE}, "x")
        self.assertEqual([(c["vin"], c["match"]["headline"]) for c in sv.found()][1], (GOOD, "Not a match"))
        sv.save_found({"vin": GOOD, "not_a_match": False, "price": 9000}, "x")
        self.assertEqual(sv.found()[0]["vin"], GOOD)


class Wants(Case):
    def test_everyone_has_their_own_list(self):
        sv, *_ = self.ready()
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
        level = lambda want, ad: {c["key"]: c["state"] for c in M.match(want, ad, GOOD, None)["checks"]}
        self.assertEqual(level({"performance_cars": False}, {"trim": "P100D"})["trim"], "no")
        self.assertEqual(level({"performance_cars": True, "trims": ["100D"]}, {"trim": "P100D"})["trim"], "yes")
        self.assertEqual(level({"performance_cars": True, "trims": ["75D"]}, {"trim": "P100D"})["trim"], "no")
        self.assertEqual(level({"paint_maybe": ["black"]}, {"paint": "Black"})["paint"], "maybe")


class Raw(Case):
    def test_cleaning(self):
        got = raw.clean({"response": {"vin": GOOD, "seatsName": "Black", "cityStreets": True, "fullSelfDriving": "x", "driverAssist": 1, "ownerName": "Pat", "owner": {"a": 1}, "city": "Reno", "vehicleName": "Zippy",
                                      "equipmentPrice": [{"code": "$SC01", "name": "Free"}]}, "error": "Bearer abcdefghijklm and my-secret-1 and eyJhbGciOiJIUzI1NiJ9.eyJzdWIi.sig, pat@example.com",
                         "access_token": "t", "clientSecret": "s"}, ("my-secret-1",))
        r = got["response"]
        self.assertEqual((r["seatsName"], r["cityStreets"], r["fullSelfDriving"], r["driverAssist"], r["equipmentPrice"]), ("Black", True, "x", 1, [{"code": "$SC01", "name": "Free"}]))
        for k in ("ownerName", "owner", "city", "vehicleName"):
            self.assertIn("about a person", r[k])
        text = json.dumps(got)
        for gone in ("Pat", "my-secret-1", "eyJ", "abcdefghijklm", "pat@", '"t"', '"s"'):
            self.assertNotIn(gone, text)

    def test_raw_answer_and_what_is_unknown(self):
        sv, a, _ = self.ready()
        with self.assertRaisesRegex(S.Problem, "hasn't been looked up"):
            sv.raw(GOOD)
        sv.lookup(ANN, GOOD, a)
        r = sv.raw(GOOD)
        self.assertEqual((r["whole"], r["unknown"]["codes"], r["unknown"]["fields"]), (True, [{"code": "ZZ99", "name": None}], ["ownerName"]))
        self.assertEqual(r["body"]["response"]["batterySoH"], "93%")
        self.assertEqual((sv.unknowns()["codes"][0]["cars"], self.fake.specs()), (1, 1))
        sv.store.db.execute("DELETE FROM raw")  # a car saved before answers were kept
        self.assertEqual((sv.raw(GOOD)["whole"], sv.raw(GOOD)["body"]["vin"]), (False, GOOD))
        for name in os.listdir(self.d):
            data = open(f"{self.d}/{name}", "rb").read()
            for never in (b"must never be stored", b"ann-secret-1", b"ann-client-id", b"tok-ann"):
                self.assertNotIn(never, data)

    def test_errors_are_kept_for_their_owner_only(self):
        sv, a, b = self.ready()
        self.fake.mode[SUV] = 412
        with self.assertRaises(S.Problem):
            sv.lookup(ANN, SUV, a)
        self.fake.mode[SUV] = "timeout"
        with self.assertRaises(S.Problem):
            sv.lookup(ANN, SUV, a)
        self.fake.bad_ids.add("wrong-client-id")
        with self.assertRaises(S.Problem):
            sv.add_account(ANN, "Typo", "wrong-client-id", "wrong-secret-1")
        rows = sv.store.answers(ANN)
        self.assertEqual([(r["step"], r["status"], r["vin"]) for r in rows], [("sign-in", 401, None)] * 2 + [("lookup", None, SUV), ("lookup", 412, SUV)])
        self.assertEqual(rows[3]["body"], {"error": "x"})
        self.assertIn("Register with Tesla", rows[3]["said"])
        self.assertEqual(sv.store.answers(BOB), [])
        sv.store.save_answers(ANN, "Main", GOOD, [("lookup", 500, "null")] * 130, "x")
        self.assertEqual(len(sv.store.answers(ANN, limit=500)), S.ANSWERS)

    def test_a_logging_problem_never_loses_a_paid_record(self):
        sv, a, _ = self.ready()
        sv.store.save_answers = lambda *x: (_ for _ in ()).throw(sqlite3.OperationalError("full"))
        self.assertTrue(sv.lookup(ANN, GOOD, a)[1])
        self.assertTrue(sv.saved(GOOD))


class Upgrades(Case):
    def test_older_data_is_copied_then_upgraded(self):
        sv, a, _ = self.ready()
        sv.lookup(ANN, GOOD, a), sv.save_found({"vin": PLAIN}, "x")
        sv.store.db.close()
        db = S.upgrade(self.d + "/cars.db", S.STEPS + ["ALTER TABLE cars ADD COLUMN stars INTEGER"])
        self.assertEqual(db.execute("SELECT vin, stars FROM cars").fetchall()[0][:], (GOOD, None))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM found").fetchone()[0], 1)
        db.close()
        copy = [f for f in os.listdir(self.d) if ".before-" in f]
        self.assertEqual(len(copy), 1)
        self.assertEqual(sqlite3.connect(f"{self.d}/{copy[0]}").execute("SELECT vin FROM cars").fetchall(), [(GOOD,)])
        with self.assertRaisesRegex(S.CantStart, "newer version"):
            S.upgrade(self.d + "/cars.db")

    def test_failed_upgrade_changes_nothing(self):
        sv, a, _ = self.ready()
        sv.lookup(ANN, GOOD, a)
        sv.store.db.close()
        with self.assertRaisesRegex(S.CantStart, "left exactly as they were"):
            S.upgrade(self.d + "/cars.db", S.STEPS + ["DELETE FROM cars; ALTER TABLE nothing ADD COLUMN x"])
        db = S.upgrade(self.d + "/cars.db")
        self.assertEqual(db.execute("SELECT vin FROM cars").fetchone()[0], GOOD)
        db.close()

    def test_old_config_gets_new_settings_and_is_never_rewritten(self):
        self.write({"want": {"home": "Springfield, IL", "price": 15000}, "my_own_note": "keep me"})
        sv = self.service()
        self.assertEqual(sv.store.settings()["want"]["models"], ["Model S", "Model X"])
        sv.add_account(ANN, "Main", "ann-client-id", "ann-secret-1")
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

    def test_an_account_added_by_hand_while_running_is_kept(self):
        sv, a, _ = self.ready()
        raw = json.load(open(self.c + "/config.json"))
        raw["accounts"].append({"owner": ANN, "name": "By hand", "client_id": "hand-client-id", "client_secret": "hand-secret-1"})
        time.sleep(0.01)
        self.write(raw)
        sv.store.person("user:cy", "Cy", "")
        self.assertEqual([x["name"] for x in sv.store.accounts(ANN)], ["Main", "By hand"])
        self.assertNotIn("hand-secret-1", open(self.c + "/config.json").read())

    def test_restart_keeps_everything(self):
        sv, a, _ = self.ready()
        sv.lookup(ANN, GOOD, a), sv.save_found({"vin": PLAIN, "price": 5}, "x"), sv.store.set_connector(ANN, "k", "2026-01-01")
        sv.store.db.close()
        sv = Service(S.Store(self.c, self.d), self.fake)
        self.addCleanup(sv.store.db.close)
        self.assertEqual((len(sv.cars()), len(sv.found()), sv.store.connector()["key"], sv.store.accounts(ANN)[0]["left_cents"]), (1, 1, "k", 990))
        self.assertFalse(sv.lookup(BOB, GOOD)[1])


class Site(Case):
    KEY = "Basic " + base64.b64encode(b"claude:a-long-random-password").decode()

    def setUp(self):
        super().setUp()
        self.log = []
        main.log = self.log.append
        self.start()

    def start(self):
        self.web, self.mcp = main.start(self.c, self.d, self.fake)
        self.addCleanup(lambda s=(self.web, self.mcp): [x.shutdown() or x.server_close() for x in s])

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
        return re.search(r'name="csrf" value="([^"]+)"', self.ask("GET", "/accounts", who=who)[1])[1]

    def add(self, who="Ann"):
        return self.ask("POST", "/accounts/add", {"csrf": self.csrf(who), "name": f"{who} main", "client_id": f"{who}-client-id", "client_secret": f"{who}-very-secret"}, who=who)

    def rpc(self, method, params=None, key=KEY, **h):
        st, body, _ = self.ask("POST", "/mcp", js={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, who=None, server=self.mcp, **({"Authorization": key} if key else {}), **h)
        return st, json.loads(body) if body else None

    def tool(self, name, **args):
        st, b = self.rpc("tools/call", {"name": name, "arguments": args})
        self.assertEqual(st, 200, b)
        return json.loads(b["result"]["content"][0]["text"])

    def test_nobody_gets_in_without_a_login(self):
        for path in ("/", "/cars", "/accounts", "/car/" + GOOD, "/api/me", "/api/cars"):
            self.assertEqual(self.ask("GET", path, who=None)[0], 401, path)
        self.assertEqual(self.ask("POST", "/lookup", {"vin": GOOD}, who=None)[0], 401)
        c = http.client.HTTPConnection("127.0.0.1", self.web.server_port)
        c.putrequest("GET", "/")
        c.putheader("Remote-User", "ann"), c.putheader("Remote-User", "bob")
        c.endheaders()
        self.assertEqual(c.getresponse().status, 401)
        c.close()
        self.assertEqual(self.ask("GET", "/healthz", who=None)[0], 200)

    def test_odd_paths_are_refused(self):
        for path in ("/mcp%2f..%2faccounts", "/..%2faccounts", "/static/../main.py", "//accounts", "/car/%2e%2e/x", "/static/..%5cmain.py"):
            for srv in (self.web, self.mcp):
                self.assertEqual(self.ask("GET", path, server=srv)[0], 400, path)

    def test_whole_flow_on_the_page(self):
        self.assertEqual(self.add()[2]["Location"], "/accounts")
        self.add("Bob")
        page = self.ask("GET", "/accounts")[1]
        self.assertIn("$10.00", page)
        self.assertIn("Bob main", page)
        self.assertNotIn("very-secret", page)
        self.assertNotIn("Ann-client-id", page)
        page = self.ask("GET", "/car/" + GOOD)[1]
        self.assertIn("could have come with free Supercharging", page)
        self.assertIn("&lt;b&gt;sample", page)
        self.assertEqual(self.fake.specs(), 0)
        acc = re.search(r'name="account" value="([^"]+)"', page)[1]
        r = self.ask("POST", "/lookup", {"csrf": self.csrf(), "vin": GOOD, "account": acc})
        self.assertEqual((r[0], r[2]["Location"]), (303, "/car/" + GOOD))
        page = self.ask("GET", "/car/" + GOOD, who="Bob")[1]
        for want in ("SC01", "Free for life, and it transfers", "Bought", "Hardware 3", "$112,200", "ZZ99", "Not named by Tesla", "93% health", "static-assets.tesla.com", "Looked up"):
            self.assertIn(want, page)
        self.assertIn("100D", self.ask("GET", "/cars", who="Bob")[1])
        self.assertEqual(self.ask("POST", "/lookup", {"csrf": self.csrf("Bob"), "vin": PLAIN, "account": acc}, who="Bob")[0], 303)
        self.assertEqual(self.fake.specs(), 1)
        self.assertFalse(any("secret" in x or "client-id" in x for x in self.log))

    def test_button_to_the_ad(self):
        svc = self.web.RequestHandlerClass.svc
        svc.save_found({"vin": GOOD, "marketplace": "Facebook", "link": "https://example.com/a?b=1&c=2"}, "x"), svc.save_found({"vin": SUV, "link": "https://www.cars.example/9", "marketplace": "Dealer site"}, "x")
        svc.save_found({"vin": PLAIN, "marketplace": "Craigslist"}, "x")
        page = self.ask("GET", "/")[1]
        self.assertIn('href="https://example.com/a?b=1&amp;c=2" target="_blank" rel="noopener noreferrer nofollow">Open on Facebook</a>', page)
        self.assertIn("Open on cars.example</a>", page)
        self.assertNotIn("Open on Craigslist", page)
        self.assertIn("Open on Facebook</a>", self.ask("GET", "/car/" + GOOD)[1])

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

    def test_access_granted_later_works_at_once(self):
        granted, signins = [False], []
        def answer(method, url, headers=None, **k):
            if "oauth2" in url:
                signins.append(1)
                return 200, {"access_token": f"t{len(signins)}-{granted[0]}", "expires_in": 28800}
            return (200, {"response": {"vin": GOOD}}) if headers["Authorization"].endswith("True") else (403, {"error": "Unauthorized missing scopes"})
        t = T.Tesla(http=answer)
        with self.assertRaises(T.TeslaError):
            t.specs("k", "id", "secret", GOOD)
        self.assertEqual(len(signins), 1)
        granted[0] = True
        self.assertEqual(t.specs("k", "id", "secret", GOOD)["vin"], GOOD)
        t.specs("k", "id", "secret", GOOD)
        self.assertEqual(len(signins), 2)  # a good sign-in is still kept

    def test_options_call(self):
        self.add()
        acc = lambda: self.web.RequestHandlerClass.svc.store.accounts(ANN)[0]
        left = lambda: acc()["left_cents"]
        test = lambda vin=GOOD, who="Ann": self.ask("POST", "/try-options", {"csrf": self.csrf(who), "vin": vin, "account": acc()["id"]}, who=who)
        said = lambda r: json.loads(base64.urlsafe_b64decode(r[2]["Set-Cookie"].split(";")[0][4:]))
        self.assertIn("Test Tesla&#39;s options call".replace("&#39;", "'"), self.ask("GET", "/answers")[1])
        for answer, words, cost in (((403, {"error": "Unauthorized missing scopes"}), "refused .error 403.*Counted as", 10), ((404, None), "nothing to show.*Counted as", 10),
                                    ((503, "down"), "had a problem .error 503..$", 0), ((200, {"response": {}}), "gave no option codes.*Counted as", 10)):
            before = left()
            self.fake.options = lambda vin, h: answer
            r = test()
            self.assertEqual((r[0], r[2]["Location"], before - left()), (303, "/answers", cost), answer)
            self.assertRegex(said(r)[1], words)
        self.fake.options = lambda vin, h: (_ for _ in ()).throw(OSError())
        before = left()
        self.assertRegex(said(test())[1], "didn't answer in time.*Counted as")  # it may have been billed
        self.assertEqual(before - left(), 10)
        self.fake.options = lambda vin, h: (200, {"codes": [{"code": "$SC01", "displayName": "Free Supercharging", "isActive": False}, {"code": "$SC04", "displayName": "Pay Per Use", "isActive": True},
                                                            {"code": "$MI01", "displayName": "2015 Build", "ownerName": "must never be stored"}], "echo": h["Authorization"]})
        kind, text = said(test())
        self.assertEqual((kind, text), ("good", "It works for this car: Tesla gave 2 option codes, and SC04 is the Supercharging one. Counted as $0.10."))
        page = self.ask("GET", "/answers")[1]
        for want in ("Options test: 200", "<details open>", "Pay Per Use"):
            self.assertIn(want, page)
        for never in ("must never be stored", "tok-Ann"):
            self.assertNotIn(never, page)
        self.assertEqual(self.tool_off_cars(), 0)  # a test never becomes the car's record
        self.assertRegex(said(test("123"))[1], "17|VIN")
        n = len(self.fake.calls)
        self.assertRegex(said(test(who="Bob"))[1], "isn't one of your accounts")
        self.web.RequestHandlerClass.svc.store.set_used(ANN, acc()["id"], 900)
        self.assertRegex(said(test())[1], "monthly stop")
        self.assertEqual(len(self.fake.calls), n)

    def tool_off_cars(self):
        return len(self.web.RequestHandlerClass.svc.store.cars())

    def test_a_message_shows_once(self):
        r = self.ask("POST", "/preferences", {"csrf": self.csrf(), "price": "18500"})
        sent = r[2]["Set-Cookie"]
        st, page, head = self.ask("GET", "/", Cookie=sent.split(";")[0])
        self.assertIn("Saved. Cars are ranked", page)
        self.assertRegex(head["Set-Cookie"], "^say=; Path=/; Max-Age=0")
        self.assertEqual(sent.split("; ")[1], "Path=/")  # the same path, or the browser would keep the old one
        st, page, head = self.ask("GET", "/accounts", Cookie="say=")
        self.assertNotIn("Saved. Cars are ranked", page)
        self.assertIsNone(head["Set-Cookie"])

    def test_first_visit_points_to_preferences(self):
        os.remove(self.c + "/config.json")
        with open(self.c + "/config.json", "w") as f:
            json.dump({"web_port": 0, "connector_port": 0}, f)
        self.start()
        self.assertIn('href="/preferences">Set your preferences', self.ask("GET", "/")[1])
        self.ask("POST", "/preferences", {"csrf": self.csrf(), "models": "Model S"})
        self.assertNotIn("What are you looking for?", self.ask("GET", "/")[1])

    def test_works_with_no_tesla_account(self):
        self.ask("POST", "/connector", {"csrf": self.csrf(), "do": "on"})
        self.assertEqual(self.tool("save_found_cars", cars=[{"vin": GOOD, "price": 9000}])["added"], [GOOD])
        self.assertEqual(self.ask("POST", "/preferences", {"csrf": self.csrf(), "price": "15000"})[0], 303)
        for path in ("/", "/cars", "/accounts", "/answers", "/preferences", "/car/" + GOOD):
            self.assertEqual(self.ask("GET", path)[0], 200, path)
        self.assertEqual((self.fake.specs(), self.tool("list_found_cars")["count"]), (0, 1))

    def test_missing_scope_says_how_to_ask(self):
        jwt = lambda scopes: "x." + base64.urlsafe_b64encode(json.dumps({"scp": scopes}).encode()).decode().rstrip("=") + ".y"
        self.assertEqual([T.grants_specs(x) for x in (jwt(["openid"]), jwt(["openid", "vehicle_specs"]), "tok-1", "a.b.c")], [False, True, None, None])
        svc = self.web.RequestHandlerClass.svc
        svc.tesla.http = lambda *a, **k: (200, {"access_token": jwt(["openid"]), "expires_in": 60}) if "oauth2" in a[1] else (403, {"error": "forbidden"})
        self.add()
        with self.assertRaisesRegex(S.Problem, "hasn't given this account's app Vehicle Specs"):
            svc.lookup(ANN, GOOD, svc.store.accounts(ANN)[0]["id"])
        self.assertEqual(svc.store.accounts(ANN)[0]["left_cents"], 1000)
        svc.tesla.http = lambda *a, **k: (400, {"error": "invalid_scope"}) if "vehicle_specs" in k["form"]["scope"] else (200, {"access_token": "plain", "expires_in": 60})
        self.assertRegex(svc.add_account(ANN, "Second", "second-client", "second-secret"), "added, but Tesla hasn't given its app Vehicle Specs, so lookups won't work")
        with self.assertRaisesRegex(S.Problem, "hasn't given this app Vehicle Specs"):  # a lookup never settles for the plain sign-in
            svc.lookup(ANN, GOOD, svc.store.accounts(ANN)[1]["id"])
        svc.tesla.http = lambda *a, **k: (401, {"error": "invalid_client"})
        with self.assertRaisesRegex(S.Problem, "didn't accept this client ID and secret.*wasn't added"):
            svc.add_account(ANN, "Third", "third-client", "third-secret")

    KEY = "/.well-known/appspecific/com.tesla.3p.public-key.pem"

    def register(self, address="finder.example.com", who="Ann"):
        svc = self.web.RequestHandlerClass.svc
        aid = svc.store.accounts("user:" + who.lower())[0]["id"]
        r = self.ask("POST", "/accounts/register", {"csrf": self.csrf(who), "id": aid, "address": address}, who=who)
        self.assertEqual((r[0], r[2]["Location"]), (303, "/accounts"))
        return self.ask("GET", "/accounts", who=who, Cookie=r[2]["Set-Cookie"].split(";")[0])[1]

    def test_register_with_tesla(self):
        self.add()
        svc = self.web.RequestHandlerClass.svc
        self.assertEqual(self.ask("GET", self.KEY, who=None)[0], 404)
        self.assertIn("web address this page opens at", self.register("nonsense"))
        self.fake.hosted = lambda url: (302, "sign in")
        self.assertIn("still asks for a login", self.register("https://Finder.example.com/"))
        st, pem, head = self.ask("GET", self.KEY, who=None)
        self.assertEqual((st, pem.splitlines()[0].strip("-")), (200, "BEGIN PUBLIC KEY"))
        self.assertNotIn("PRIVATE", open(self.c + "/config.json").read())
        self.fake.hosted = lambda url: (200, pem) if url == "https://finder.example.com" + self.KEY else self.fail(url)
        self.fake.partner = lambda m, u, js: (400, {"error": "Root domain must match registered allowed origin"})
        self.assertIn("Allowed Origin", self.register())
        self.fake.partner = lambda m, u, js: (200, {"response": {"public_key": "04" + "ab" * 64}})
        self.assertIn("read a different key", self.register())
        self.assertIsNone(svc.store.accounts(ANN)[0]["registered"])
        asked = []
        self.fake.partner = lambda m, u, js: asked.append((m, js)) or (200, {"response": {"public_key": S.point(pem)}})
        page = self.register()
        self.assertIn("Tesla registered Ann main for finder.example.com", page)
        self.assertIn("Registered with Tesla for finder.example.com on", page)
        self.assertEqual(asked, [("POST", {"domain": "finder.example.com"})])
        self.assertEqual(self.ask("GET", self.KEY, who=None)[1], pem)
        self.assertEqual(self.fake.specs(), 0)
        self.assertEqual(S.Store(self.c, self.d).tesla_key("finder.example.com"), pem)  # after a restart

    def test_a_key_tesla_already_has(self):
        self.add()
        self.fake.hosted = lambda url: (_ for _ in ()).throw(OSError("no way back in"))  # Tesla may still reach it
        pem = self.web.RequestHandlerClass.svc.store.tesla_key("finder.example.com", make=True)
        self.fake.partner = lambda m, u, js: (422, {"error": "Validation failed: Public key hash has already been taken"}) if m == "POST" else (200, {"response": {"public_key": S.point(pem)}})
        self.assertIn("already has this site&#x27;s key", self.register())
        self.fake.partner = lambda m, u, js: (422, {"error": "Public key hash has already been taken"}) if m == "POST" else (404, None)
        self.assertIn("belongs to another app", self.register())
        self.assertIn("Registration: 422", self.ask("GET", "/answers")[1])

    def test_the_open_path_opens_nothing_else(self):
        svc = self.web.RequestHandlerClass.svc
        a, b = svc.store.tesla_key("one.example.com", make=True), svc.store.tesla_key("two.example.com", make=True)
        self.assertNotEqual(a, b)
        self.assertEqual([self.ask("GET", self.KEY, who=None, Host=h)[1] for h in ("one.example.com", "two.example.com:443")], [a, b])
        self.assertEqual(self.ask("GET", self.KEY, who=None, Host="three.example.com")[0], 404)
        before = json.dumps(svc.store.settings()["people"])
        self.assertEqual(self.ask("GET", self.KEY, who="Mallory", Host="one.example.com")[1], a)
        self.assertEqual(json.dumps(svc.store.settings()["people"]), before)
        for path in ("/.well-known/", "/.well-known/appspecific/", self.KEY + "/", self.KEY + "/accounts", self.KEY.upper()):
            self.assertEqual(self.ask("GET", path, who=None)[0], 401, path)
        for path in (self.KEY + "/../../../accounts", self.KEY + "%2f..%2faccounts", "/" + self.KEY, self.KEY + "/%2e%2e/accounts", self.KEY + "\\..\\accounts", self.KEY + ";/accounts"):
            self.assertEqual(self.ask("GET", path, who="Mallory")[0], 400, path)
        self.assertEqual(self.ask("POST", self.KEY, {"x": 1}, who=None)[0], 401)
        self.assertEqual(self.ask("GET", self.KEY, who=None, server=self.mcp)[0], 404)

    def test_raw_pages_and_tool(self):
        self.add(), self.add("Bob")
        self.ask("POST", "/connector", {"csrf": self.csrf(), "do": "on"})
        self.assertEqual(self.ask("GET", "/raw/" + GOOD)[0], 400)
        self.tool("look_up_vins", vins=[GOOD], use_credit=True)
        self.fake.mode[SUV] = 403
        self.tool("look_up_vins", vins=[SUV], use_credit=True)
        page = self.ask("GET", "/raw/" + GOOD, who="Bob")[1]
        for text in ("ZZ99", "data-copy", "batterySoHTimestamp", "1 option code and 1 field"):
            self.assertIn(text, page)
        self.assertIn(f'href="/raw/{GOOD}"', self.ask("GET", "/car/" + GOOD)[1])
        self.assertIn("Lookup: 403", self.ask("GET", "/answers")[1])
        self.assertNotIn("403", self.ask("GET", "/answers", who="Bob")[1])
        out = self.tool("raw_answers", vin=GOOD)
        self.assertEqual((out["car"]["not_recognized"]["codes"][0]["code"], out["car"]["answer"]["response"]["trim"]), ("ZZ99", "100D"))
        out = self.tool("raw_answers", errors_only=True)
        self.assertEqual([(a["status"], a["answer"]) for a in out["last_answers"]], [(403, {"error": "x"})])
        self.assertEqual(self.fake.specs(), 2)
        for path in ("/raw/" + GOOD, "/answers", "/api/raw/" + GOOD):
            self.assertEqual(self.ask("GET", path, who=None)[0], 401)

    def test_connector_uses_its_persons_list(self):
        self.add()
        self.ask("POST", "/connector", {"csrf": self.csrf(), "do": "on"})
        self.ask("POST", "/preferences", {"csrf": self.csrf(), "home": "Boulder, CO", "models": "Model S"})
        self.tool("save_found_cars", cars=[{"vin": GOOD, "location": "Denver, CO"}])
        out = self.tool("list_found_cars")
        self.assertEqual((out["want_list"]["home"], out["cars"][0]["home"]), ("Boulder, CO", "Boulder, CO"))

    def test_forms_from_elsewhere_are_refused(self):
        self.add()
        self.assertEqual(self.ask("POST", "/lookup", {"vin": GOOD, "account": "x"}, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.ask("POST", "/lookup", {"vin": GOOD, "account": "x"}, Sec_Fetch_Site="cross-site")[0], 403)
        self.assertEqual(self.ask("POST", "/accounts/remove", {"id": "x", "csrf": self.csrf("Bob")})[2]["Location"], "/")
        self.assertEqual(self.fake.specs(), 0)

    def test_hostile_ad_text(self):
        x = '"><script>alert(1)</script>'
        svc = self.web.RequestHandlerClass.svc
        svc.save_found({"vin": GOOD, "trim": x, "paint": x, "note": x, "seller": x, "marketplace": x, "why": x, "location": x, "link": 'https://example.com/"onmouseover="x'}, x)
        for path in ("/", "/car/" + GOOD):
            page = self.ask("GET", path)[1]
            self.assertNotIn("<script>alert", page)
            self.assertNotIn('"onmouseover=', page)
        self.assertIn("default-src 'none'", self.ask("GET", "/")[2]["Content-Security-Policy"])

    def test_connector(self):
        self.assertEqual(self.rpc("ping", key=None)[0], 401)
        self.assertEqual(self.rpc("ping")[0], 403)
        self.add()
        self.ask("POST", "/connector", {"csrf": self.csrf(), "do": "on"})
        st, b = self.rpc("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual((st, b["result"]["protocolVersion"]), (200, "2025-06-18"))
        self.assertEqual(self.rpc("ping", key="Basic " + "A" * 40)[0], 403)
        self.assertEqual(self.rpc("ping", Origin="https://evil.example")[0], 403)
        self.assertEqual([t["name"] for t in self.rpc("tools/list")[1]["result"]["tools"]], ["look_up_vins", "list_cars", "credit_left", "save_found_cars", "list_found_cars", "raw_answers"])
        for path in ("/", "/accounts", "/cars", "/api/cars"):
            self.assertEqual(self.ask("GET", path, server=self.mcp, Authorization=self.KEY)[0], 404)
        out = self.tool("save_found_cars", cars=[{"vin": GOOD, "price": 19000, "location": "Chicago, IL", "call": "look it up", "why": "Good."}, {"vin": "BAD123"}, {"price": 1}])
        self.assertEqual((out["added"], len(out["flagged"]), len(out["not_saved"])), ([GOOD, "BAD123"], 1, 1))
        out = self.tool("look_up_vins", vins=[GOOD, PLAIN, "nope"])
        self.assertEqual((out["not_saved"], self.fake.specs()), ([GOOD, PLAIN], 0))
        out = self.tool("look_up_vins", vins=[GOOD, PLAIN], use_credit=True)
        self.assertEqual((len(out["cars"]), self.fake.specs(), out["account"][0]["estimated_credit_left"]), (2, 2, "$9.80 of $10.00"))
        self.assertEqual(self.tool("list_cars", only_matches=True)["count"], 1)
        found = self.tool("list_found_cars", vin=GOOD)["cars"][0]
        self.assertEqual((found["match"]["level"], found["notes"][0]["kind"]), ("checks-out", "find"))
        self.ask("POST", "/accounts/add", {"csrf": self.csrf(), "name": "Second", "client_id": "second-client", "client_secret": "second-secret"})
        self.assertIn("Ask which account pays", self.tool("look_up_vins", vins=[SUV], use_credit=True)["problem"])
        self.assertEqual(self.fake.specs(), 2)
        self.assertNotIn("a-long-random", open(self.c + "/config.json").read())
        self.assertNotIn("Y2xhdWRl", open(self.c + "/config.json").read())

    def test_connector_spends_only_its_owners_credit(self):
        self.add("Bob"), self.add()
        self.ask("POST", "/connector", {"csrf": self.csrf(), "do": "on"})
        self.ask("POST", "/connector", {"csrf": self.csrf("Bob"), "do": "on"}, who="Bob")
        self.assertEqual([a["name"] for a in self.tool("credit_left")["accounts"]], ["Ann main"])
        self.assertIn("No single account", self.tool("look_up_vins", vins=[GOOD], use_credit=True, account="Bob main")["problem"])

    def test_cant_start_says_so(self):
        open(self.c + "/config.json", "w").write('{"web_port": 0, ')
        main.start(self.c, self.d)
        cfg = {"web_port": 0, "connector_port": 0}
        self.write(cfg)
        db = sqlite3.connect(self.d + "/cars.db")
        db.execute("PRAGMA user_version=99"), db.commit(), db.close()
        web, mcp = main.start(self.c, self.d)
        st, body, _ = self.ask("GET", "/", server=web)
        self.assertEqual(st, 503)
        self.assertIn("newer version", body)
        self.assertEqual(self.ask("POST", "/mcp", js={}, server=mcp)[0], 503)


if __name__ == "__main__":
    unittest.main()
