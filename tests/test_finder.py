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

from fakes import EARLY, GOOD, LATE, PLAIN, SUV, THREE, WANT, make
import main
import match as M
import pages as P
import same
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
        self.write({"want_list": WANT, "web_port": 0})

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
        ad = {"trim": "100D", "price": 35000, "miles": 25000, "paint": "Red Multi-Coat", "interior": "Tan"}
        judge = lambda vin=GOOD, **k: M.match(WANT, {**ad, **k}, vin)
        self.assertEqual(judge()["headline"], "Good match so far")
        self.assertEqual(judge(EARLY)["headline"], "Not a match: FSD, bought, Year")
        self.assertEqual({c["key"]: c["state"] for c in judge(free_supercharging=True, fsd=False)["checks"] if c["key"] in ("free_supercharging", "fsd")}, {"free_supercharging": "claimed", "fsd": "no"})
        self.assertEqual([judge(trim="P100D")["level"], judge(price=41000)["level"], judge(LATE)["level"]], ["no", "near", "no"])
        self.assertEqual({c["key"] for c in M.match({}, {}, GOOD)["checks"]}, set())
        st = lambda key, **k: {c["key"]: c["state"] for c in judge(**k)["checks"]}.get(key)
        self.assertEqual([st("computer", computer=x) for x in ("HW1", "HW2", "HW2.5", "HW3", "Hardware 4", "AP 2.0")], ["no", "no", "yes", "yes", "yes", "no"])
        self.assertEqual([st("mcu", mcu=x) for x in ("MCU1", "MCU2")], ["maybe", "yes"])
        self.assertEqual([st("title", title_status=x) for x in ("Clean", "Rebuilt", "Salvage", "Not clean", "")], ["yes", "no", "no", "no", "unknown"])
        self.assertEqual([st("paint", paint=x) for x in ("Red Multi-Coat", "Silver", "Sequoia Green", "Deep Blue")], ["yes", "unknown", "maybe", "no"])
        self.assertEqual([st("price", price=x) for x in (31000, 31001, 36001)], ["yes", "yes", "no"])
        free = {k: v for k, v in WANT.items() if not k.startswith(("price", "top_car"))}  # no limits set, so price and miles count against nobody
        m = M.match(free, {**ad, "price": 90000, "miles": 300000}, GOOD)
        self.assertEqual((m["level"], [c for c in m["checks"] if c["key"] in ("price", "miles")]), ("good", []))
        self.assertEqual((st("seats", interior="Black, gray headliner"), st("place", location="Billings, MT")), ("no", "no"))

    def test_accident_wording(self):
        for said, state in (("None", "yes"), ("none reported (AutoCheck)", "yes"), ("No accidents or damage reported", "yes"), ("clean history", "yes"), ("Clean Carfax", "yes"), ("0", "yes"), ("1 owner, no accidents", "yes"),
                            ("Front-end damage", "no"), ("accident reported (AutoCheck), though the dealer says clean Carfax", "no"), ("No accidents, minor hail damage", "no"), ("None reported (repainted after damage)", "no"),
                            ("", "unknown"), (None, "unknown"), ("Not stated", "unknown"), ("unknown", "unknown")):
            self.assertEqual(M.accidents(said), state, said)

    def test_distance(self):
        self.assertAlmostEqual(M.distance("Springfield, IL", "Chicago, Illinois"), 178, delta=8)
        self.assertIsNone(M.distance("Springfield, IL", "Nowhereville, ZZ"))
        self.assertIsNone(M.distance("", "Chicago, IL"))
        self.assertEqual(M._town("St. Louis, MO"), M._town("Saint Louis, Missouri"))
        for place in ("West Chester, OH", "Liberty Township, OH", "Mt. Prospect, IL", "Ft Worth, TX", "New York, NY", "Washington, D.C.", "Chicago IL"):
            self.assertIsNotNone(M.distance("Springfield, IL", place), place)
        self.assertAlmostEqual(M.rough_distance("Springfield, IL", "Nowhereville, OH"), 365, delta=40)
        self.assertIsNone(M.rough_distance("Springfield, IL", "somewhere"))


class Found(Case):
    AD = {"vin": GOOD, "trim": "100D", "price": "$21,500", "miles": "58k", "paint": "Red", "interior": "Tan", "location": "Chicago, IL", "marketplace": "Craigslist",
          "link": "https://example.com/ad/1", "found": "2026-12-01", "seen": "2026-12-01", "call": "look it up", "why": "Right trim and color."}

    def test_add_update_and_price_history(self):
        sv = self.service()
        self.assertEqual(sv.save_found(self.AD, "Claude")["did"], "added")
        self.assertEqual(sv.save_found({"vin": GOOD, "price": 19900, "seen": "2026-12-09", "marketplace": "eBay", "link": "https://example.com/ad/2"}, "Claude")["did"], "updated")
        c = sv.found()[0]
        self.assertEqual((c["ad"]["price"], c["ad"]["miles"], c["ad"]["trim"], c["ad"]["found"], c["ad"]["seen"]), (19900, 58000, "100D", "2026-12-01", "2026-12-09"))
        self.assertEqual([p["price"] for p in c["prices"]], [21500, 19900])
        self.assertEqual([x["marketplace"] for x in c["ad"]["ads"]], ["Craigslist", "eBay"])
        self.assertAlmostEqual(c["miles_away"], 178, delta=8)
        sv.save_found({"vin": GOOD, "location": "Nowhereville, OH", "accidents": True, "screen_checked": True, "something_new": 1}, "Claude")
        c = sv.found()[0]
        self.assertEqual((c["miles_rough"], c["ad"]["accidents"], c["ad"]["screen_checked"]), (True, "Reported", True))
        self.assertGreater(c["miles_away"], 300)

    def test_bad_vin_is_flagged_not_dropped(self):
        sv = self.service()
        wrong = GOOD[:-1] + ("1" if GOOD[-1] != "1" else "2")
        self.assertIn("check digit", sv.save_found({"vin": wrong}, "x")["problem"])
        self.assertTrue(sv.found()[0]["vin_problem"])

    def test_refuses_bad_links_and_values(self):
        sv = self.service()
        for bad in ({"link": "javascript:alert(1)"}, {"link": "data:text/html,x"}, {"price": "cheap"}, {"fsd": "yes"}, {"found": "yesterday"}, {"call": "buy it"}, {"miles": -5}, {"screen_checked": "yes"}, {"status": "maybe"}, {"id": "7"}, {"id": 7}):
            with self.assertRaises(S.Problem, msg=bad):
                sv.save_found({"vin": GOOD, **bad}, "x")

    def test_best_match_first(self):
        sv = self.service()
        sv.save_found({"vin": THREE, "price": 9000}, "x"), sv.save_found({"vin": LATE}, "x"), sv.save_found(self.AD, "x")
        self.assertEqual(sv.found()[0]["vin"], GOOD)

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
        sv.save_found({"vin": PLAIN, "price": 9000}, "x"), sv.save_found({"vin": GOOD, "call": "skip it"}, "x")
        self.assertEqual([c["vin"] for c in sv.found()], [PLAIN, GOOD, LATE])  # one to skip comes after the ones that fit as well


class SameCar(unittest.TestCase):
    """Two ads, one car? A wrong yes hides a car, so an unclear case has to stay a maybe."""
    ONE = {"model": "Model S", "year": 2016, "trim": "90D", "paint": "Midnight Silver Metallic", "interior": "Black", "miles": 72410, "location": "Chicago, IL"}

    def said(self, vin=None, **k):
        return same.compare(same.facts(self.ONE), same.facts({**self.ONE, **k}, vin))

    def test_the_same_car_worded_differently(self):
        for k in ({}, {"paint": "gray"}, {"paint": "dark gray"}, {"interior": "black leather"}, {"miles": 73100}, {"location": "Evanston, IL"}, {"trim": "90D AWD"}, {"interior": None}, {"price": 5}, {"seller": "B"},
                  {"location": None}, {"location": None, "interior": None}):
            self.assertEqual(self.said(**k), "same", k)

    def test_unknown_is_not_a_difference_but_not_proof_either(self):
        for k in ({"paint": None}, {"trim": None}, {"year": None}, {"miles": 75000}, {"interior": None, "miles": 73100}, {"location": None, "miles": 73100}, {"miles": None}, {"trim": "90"}, {"paint": "silver metallic, light silver"},
                  {"location": "Denver, CO"}):
            self.assertEqual(self.said(**k), "maybe", k)
        self.assertEqual(same.compare(same.facts({**self.ONE, "mcu": "MCU1"}), same.facts({**self.ONE, "mcu": "MCU2"})), "maybe")  # a swapped part

    def test_a_known_conflict_is_another_car(self):
        for k in ({"trim": "100D"}, {"interior": "white"}, {"paint": "red"}, {"year": 2017}, {"model": "Model X"}, {"miles": 90000}, {"location": "Denver, CO", "miles": 73000}, {"miles": None, "location": None}):
            self.assertEqual(self.said(**k), "no", k)
        self.assertEqual(self.said(vin=SUV), "no")
        self.assertEqual(same.compare(same.facts({}), same.facts({})), "no")

    def test_links(self):
        key = same.link_key
        for a, b in (("https://www.facebook.com/marketplace/item/123456/?ref=search&tracking=x", "https://m.facebook.com/marketplace/item/123456"), ("https://www.ebay.com/itm/2016-Tesla/287820000001?hash=item4&_trkparms=z", "https://ebay.com/itm/287820000001"),
                     ("http://dealer.example/car/9/?utm_source=x#photos", "https://www.dealer.example/car/9")):
            self.assertEqual(key(a), key(b))
        self.assertNotEqual(key("https://dealer.example/car?id=1"), key("https://dealer.example/car?id=2"))
        self.assertEqual([key(x) for x in (None, "", "nonsense", "http://[bad")], [None] * 4)


class NoVin(Case):
    CAR = {**SameCar.ONE, "price": 19000, "link": "https://example.com/fb/1", "marketplace": "Facebook"}

    def test_a_car_without_a_vin(self):
        sv = self.service()
        with self.assertRaisesRegex(S.Problem, "link"):
            sv.save_found({"year": 2016, "price": 1}, "x")
        a = sv.save_found(self.CAR, "x")
        self.assertEqual((a["vin"], a["problem"], a["did"]), (None, None, "added"))
        b = sv.save_found({"link": self.CAR["link"] + "?utm_source=x", "price": 18000, "trim": "75D"}, "x")  # the same ad, whatever else changed
        self.assertEqual((b["id"], b["did"], b["by"]), (a["id"], "updated", "link"))
        c = sv.save_found({**self.CAR, "link": "https://example.com/other/5", "trim": "75D", "price": 17000}, "x")  # the same car on another site
        self.assertEqual((c["id"], c["by"]), (a["id"], "details"))
        d = sv.save_found({"vin": PLAIN, "link": self.CAR["link"]}, "x")  # its VIN turns up in the ad
        self.assertEqual((d["id"], d["did"], d["vin"]), (a["id"], "updated", PLAIN))
        car, = sv.found()
        self.assertEqual(([p["price"] for p in car["prices"]][-1], len(car["ad"]["ads"])), (17000, 2))

    def test_an_unclear_one_is_kept_and_flagged(self):
        sv = self.service()
        a = sv.save_found(self.CAR, "x")
        b = sv.save_found({**self.CAR, "link": "https://example.com/other/5", "paint": None}, "x")
        self.assertEqual((b["did"], b["maybe"]), ("added", [a["id"]]))
        self.assertEqual([c["maybe"][0]["id"] for c in sv.found()].count(a["id"]), 1)
        sv.store.settle(a["id"], b["id"], False)
        sv.save_found({"link": "https://example.com/other/5", "price": 5}, "x")
        self.assertEqual([c["maybe"] for c in sv.found()], [[], []])  # a no stays a no
        self.assertEqual(sv.store.settle(b["id"], a["id"], True), a["id"])
        self.assertEqual(len(sv.found()), 1)

    def test_two_that_fit_equally_well_are_never_guessed_between(self):
        sv = self.service()
        a, b = sv.save_found({**self.CAR, "vin": PLAIN, "model": "Model S"}, "x"), sv.save_found({**self.CAR, "vin": make("5YJSZ9Z2", "G", "F", 160001), "link": "https://example.com/2"}, "x")
        self.assertEqual((a["maybe"], b["maybe"]), ([], []))  # two VINs are two cars
        c = sv.save_found({**self.CAR, "link": "https://example.com/3"}, "x")
        self.assertEqual((c["did"], sorted(c["maybe"])), ("added", sorted([a["id"], b["id"]])))

    def test_two_vins_never_become_one(self):
        sv = self.service()
        a = sv.save_found({"vin": PLAIN, **self.CAR}, "x")
        b = sv.save_found({"vin": GOOD, "link": self.CAR["link"]}, "x")  # the same ad shows another VIN now
        self.assertEqual((b["did"], b["maybe"], len(sv.found())), ("added", [a["id"]], 2))
        with self.assertRaisesRegex(S.Problem, "different VINs"):
            sv.store.settle(a["id"], b["id"], True)
        with self.assertRaisesRegex(S.Problem, "another VIN"):
            sv.save_found({"id": a["id"], "vin": SUV}, "x")

    def test_looking_before_opening_an_ad(self):
        sv = self.service()
        with_vin = sv.save_found({"vin": PLAIN, **self.CAR, "screen_checked": True}, "x")["id"]
        card = {"year": 2016, "trim": "90D", "miles": "72k", "price": 18500, "location": "Chicago, IL", "link": "https://elsewhere.example/7"}
        self.assertEqual([(r["is"], [c["id"] for c in r["cars"]]) for r in map(sv.check, (card, {**card, "miles": 72410, "paint": "gray"}))], [("maybe", [with_vin])] * 2)  # an ad without a VIN, and a car on the list with one
        self.assertEqual((sv.check({"link": self.CAR["link"]})["is"], sv.check({"vin": PLAIN})["known_by"], sv.check({**card, "trim": "75D"})["is"]), ("known", "vin", "new"))
        no_vin = sv.save_found({"year": 2017, "trim": "100D", "paint": "Red", "miles": 51234, "location": "Reno, NV", "link": "https://example.com/r"}, "x")["id"]
        got = sv.check({"vin": GOOD, "trim": "100D", "paint": "red", "miles": 51300, "location": "Reno, NV"})  # and the other way round
        self.assertEqual((got["is"], [c["id"] for c in got["cars"]]), ("maybe", [no_vin]))
        self.assertEqual({k: v for k, v in sv.check({"vin": PLAIN})["cars"][0].items() if k in ("price", "status", "screen_checked")}, {"price": 19000, "status": "for sale", "screen_checked": True})
        self.assertEqual(len(sv.found()), 2)  # nothing was saved


class ByHand(Case):
    def test_what_a_person_sets_stays(self):
        sv = self.service()
        cid = sv.save_found({"vin": GOOD, "price": 20000, "miles": 50000, "paint": "Red", "fsd": True, "link": "https://example.com/1", "marketplace": "eBay"}, "Claude")["id"]
        sv.edit(cid, {"price": "$18,500", "paint": "", "fsd": "no", "note": "Called them"})
        r = sv.save_found({"vin": GOOD, "price": 21000, "miles": 50100, "paint": "Blue", "fsd": True, "note": "New text"}, "Claude")
        self.assertEqual(sorted(r["kept"]), ["fsd", "note", "paint", "price"])
        c, = sv.found()
        self.assertEqual([c["ad"][k] for k in ("price", "miles", "paint", "fsd", "note")], [18500, 50100, None, False, "Called them"])
        self.assertEqual(c["by_hand"]["price"], {"now": 18500, "ad_said": 21000})
        sv.edit(cid, {"price": "21000"})  # back to what the ad says, so Claude looks after it again
        self.assertNotIn("price", sv.found()[0]["by_hand"])
        sv.store.hand_back(cid)
        self.assertEqual((sv.found()[0]["ad"]["paint"], sv.found()[0]["by_hand"]), ("Blue", {}))
        for bad in ({"price": "cheap"}, {"vin": "123"}, {"link": "javascript:1"}, {"fsd": "perhaps"}, {"found": "soon"}):
            with self.assertRaises(S.Problem):
                sv.edit(cid, bad)
        with self.assertRaises(S.Problem):
            sv.edit(999, {"price": "1"})

    def test_correcting_a_vin(self):
        sv = self.service()
        wrong = GOOD[:-1] + ("1" if GOOD[-1] != "1" else "2")
        cid = sv.save_found({"vin": wrong, "price": 20000}, "Claude")["id"]
        self.assertIn("alone", sv.edit(cid, {"vin": GOOD.lower()})[1])
        self.assertEqual((sv.found()[0]["vin"], sv.found()[0]["vin_problem"]), (GOOD, None))
        r = sv.save_found({"vin": wrong, "price": 19000}, "Claude")  # Claude reads it wrong again
        self.assertEqual((r["id"], r["vin"], r["kept"]), (cid, GOOD, ["vin"]))
        self.assertIn("check the VIN", sv.edit(cid, {"vin": wrong})[1])
        sv.edit(cid, {"vin": ""})
        self.assertEqual((sv.save_found({"vin": GOOD, "price": 1}, "Claude")["vin"], len(sv.found())), (None, 1))

    def test_adding_a_vin_that_is_already_there_makes_them_one(self):
        sv = self.service()
        a = sv.save_found({"vin": GOOD, "price": 20000, "trim": "100D", "link": "https://example.com/1", "seen": "2026-12-01", "found": "2026-11-30"}, "x")["id"]
        b = sv.save_found({"link": "https://example.com/2", "price": 18000, "miles": 40000, "seen": "2026-12-05"}, "x")["id"]
        sv.edit(b, {"note": "Mine"}), sv.store.answer(b, "yes", ["price"], "Nice")
        cid, say = sv.edit(b, {"vin": GOOD})
        c, = sv.found()
        self.assertEqual((cid, c["id"], c["vin"], c["ad"]["note"], c["ad"]["trim"], c["ad"]["price"], c["ad"]["miles"], c["answer"], c["words"]), (a, a, GOOD, "Mine", "100D", 18000, 40000, "yes", "Nice"))
        self.assertIn("one car now", say)
        self.assertEqual(([p["price"] for p in c["prices"]], len(c["ad"]["ads"]), c["ad"]["found"]), ([20000, 18000], 2, "2026-11-30"))
        self.assertEqual(sv.save_found({"link": "https://example.com/2", "price": 17000}, "x")["id"], a)

    def test_sites(self):
        sv = self.service()
        cid = sv.save_found({"vin": GOOD, "link": "https://copies.example/9", "marketplace": "Facebook", "seen_on": "Copies"}, "x")["id"]
        sv.save_found({"id": cid, "link": "https://example.com/2", "marketplace": "eBay"}, "x")
        self.assertEqual([(a["marketplace"], a["via"]) for a in sv.found()[0]["ad"]["ads"]], [("Facebook", "Copies"), ("eBay", None)])
        sv.edit(cid, {"marketplace": "Craigslist"})
        sv.save_found({"id": cid, "price": 5}, "x")
        self.assertEqual([a["marketplace"] for a in sv.found()[0]["ad"]["ads"]], ["Facebook", "Craigslist"])

    def test_correcting_a_link(self):
        sv = self.service()
        cid = sv.save_found({"vin": GOOD, "link": "https://example.com/wrong"}, "x")["id"]
        sv.edit(cid, {"link": "https://example.com/right"})
        r = sv.save_found({"vin": GOOD, "link": "https://example.com/wrong", "price": 5}, "x")
        self.assertEqual((r["kept"], [a["link"] for a in sv.found()[0]["ad"]["ads"]]), (["link"], ["https://example.com/right"]))

    def test_answers_are_the_persons_alone(self):
        sv = self.service()
        cid = sv.save_found({"vin": GOOD, "price": 5}, "x")["id"]
        sv.store.answer(cid, "no", ["price", "color"], "Too far gone")
        r = sv.save_found({"vin": GOOD, "price": 6, "dismissed": False, "answer": "yes", "reasons": [], "words": "x"}, "Claude")
        c, = sv.found()
        self.assertEqual((r["answer"], c["answer"], c["reasons"], c["words"]), ("no", "no", ["price", "color"], "Too far gone"))
        sv.store.answer(cid, None)
        self.assertEqual((sv.found()[0]["answer"], sv.found()[0]["reasons"]), (None, []))

    def test_a_note_is_not_an_answer(self):
        sv = self.service()
        a, b = sv.save_found({"vin": GOOD, "price": 5}, "x")["id"], sv.save_found({"vin": PLAIN, "price": 4}, "x")["id"]
        sv.store.answer(b, "yes", ["price"], "Nice"), sv.store.note(b, "Mine")
        before = [(c["id"], c["match"]["order"], c["answer"], c["words"]) for c in sv.found()]
        sv.store.note(a, "Call for a photo")
        self.assertEqual([(c["id"], c["match"]["order"], c["answer"], c["words"]) for c in sv.found()], before)
        sv.save_found({"id": a, "memo": "x", "own_note": "x", "note": "From the ad"}, "Claude")
        sv.store.answer(a, "no"), sv.store.answer(a, None), sv.store.hand_back(a)  # the note stays through all of it
        self.assertEqual({c["id"]: c["memo"] for c in sv.found()}, {a: "Call for a photo", b: "Mine"})
        c = sv.save_found({"link": "https://example.com/z", "price": 6}, "x")["id"]
        sv.store.note(c, "Ask about the title"), sv.edit(c, {"vin": GOOD})
        self.assertEqual(sv.found(cid=a)[0]["memo"], "Call for a photo\nAsk about the title")  # two rows become one, and neither note is lost
        with self.assertRaises(S.Problem):
            sv.store.note(99, "x")

    def test_taking_a_fact_back(self):
        sv = self.service()
        facts = {"year": 2016, "model": "Model S", "trim": "75D", "paint": "blue", "interior": "black", "options": "Sunroof", "autopilot": "FSD", "fsd": True, "free_supercharging": False, "premium_connectivity": False,
                 "computer": "HW3", "mcu": "MCU2", "screen_checked": True, "title_status": "clean", "accidents": "none", "miles": 90000, "price": 20000, "seller": "Sam", "location": "Denver, CO", "marketplace": "eBay",
                 "seen_on": "Copies", "note": "Nice", "call": "skip it", "why": "Pays per use", "not_a_match": True, "vin_from": "photo"}
        link = "https://example.com/1"
        cid = sv.save_found({"vin": GOOD, "link": link, "seen": "2026-12-01", **facts}, "x")["id"]
        sv.save_found({"id": cid, "status": "gone"}, "x")
        sv.edit(cid, {"paint": "gray"}), sv.store.answer(cid, "yes"), sv.store.note(cid, "Call")
        r = sv.save_found({"id": cid, "free_supercharging": None}, "x")
        c = sv.found()[0]
        self.assertEqual((r["cleared"], r["kept"], r["not_cleared"], c["ad"].get("free_supercharging"), c["ad"]["premium_connectivity"]), (["free_supercharging"], [], {}, None, False))
        self.assertEqual((c["ad"]["status"], c["ad"]["seen"], c["answer"], c["memo"]), ("gone", "2026-12-01", "yes", "Call"))  # it isn't a sighting
        self.assertEqual(sv.save_found({"id": cid, "free_supercharging": None}, "x")["cleared"], [])
        r = sv.save_found({"id": cid, "why": None, "vin": None, "link": None, "status": None, "found": None, "seen": None}, "x")
        self.assertEqual((r["cleared"], sorted(r["not_cleared"]), sv.found()[0]["ad"]["status"]), ([], ["found", "link", "seen", "status", "vin", "why"], "gone"))
        r = sv.save_found({"id": cid, **{k: None for k in facts}}, "x")  # everything that can be unknown
        c = sv.found()[0]
        self.assertEqual((sorted(r["cleared"]), r["kept"], r["not_cleared"]), (sorted(set(facts) - {"paint", "free_supercharging"}), ["paint"], {}))
        self.assertEqual({k for k in facts if c["ad"].get(k) is not None}, {"paint"})
        self.assertEqual((c["ad"]["paint"], c["vin"], [(a["link"], a["marketplace"], a["via"]) for a in c["ad"]["ads"]]), ("gray", GOOD, [(link, None, None)]))
        r = sv.save_found({"id": cid, "price": 19000, "fsd": None, "vin": None}, "x")  # with news, it is a sighting
        self.assertEqual((r["cleared"], sv.found()[0]["ad"]["price"], sv.found()[0]["ad"]["status"]), ([], 19000, "for sale"))
        self.assertEqual(sv.save_found({"vin": PLAIN, "fsd": None}, "x")["did"], "added")
        # a car only recognized by its details keeps what another ad said
        a = sv.save_found({**NoVin.CAR, "fsd": True}, "x")["id"]
        r = sv.save_found({**NoVin.CAR, "link": "https://example.com/other/5", "fsd": None}, "x")
        self.assertEqual((r["id"], r["by"], list(r["not_cleared"]), sv.found(cid=a)[0]["ad"]["fsd"]), (a, "details", ["fsd"], True))

    def test_status(self):
        sv = self.service()
        cid = sv.save_found({"vin": GOOD, "price": 9000, "link": "https://example.com/1", "seen": "2026-12-01"}, "x")["id"]
        sv.save_found({"vin": GOOD, "link": "https://example.com/2", "seen": "2026-12-02"}, "x")
        now = lambda: (sv.found()[0]["ad"]["status"], sv.found()[0]["ad"]["seen"], sv.found()[0]["ad"]["price"])
        sv.save_found({"id": cid, "link": "https://example.com/2", "status": "gone"}, "x")
        self.assertEqual(now(), ("for sale", "2026-12-02", 9000))  # one ad is still live
        sv.save_found({"link": "https://example.com/1", "status": "sold"}, "x")
        self.assertEqual(now(), ("sold", "2026-12-02", 9000))
        day = sv.found()[0]["ad"]["checked"]
        sv.save_found({"link": "https://example.com/1", "status": "couldn't check"}, "x")
        self.assertEqual((now()[0], sv.found()[0]["ad"]["checked"]), ("sold", day))
        sv.save_found({"link": "https://example.com/2", "price": 8000}, "x")  # it turns up again
        self.assertEqual((now()[0], now()[2], [p["price"] for p in sv.found()[0]["prices"]]), ("for sale", 8000, [9000, 8000]))
        sv.edit(cid, {"status": "sold"})
        self.assertNotIn("status_news", sv.found()[0]["ad"])
        r = sv.save_found({"link": "https://example.com/2", "price": 8000}, "x")
        self.assertEqual((now()[0], r["kept"], sv.found()[0]["ad"]["status_news"]), ("sold", ["status"], "for sale") if r["kept"] else ("sold", [], "for sale"))


class Wants(Case):
    def test_reading_a_list(self):
        self.assertEqual(wants.read(WANT), WANT)
        got = wants.read({"home": "Boulder, CO", "states_out": "Montana, me", "models": ["s", "model x"], "trims": ["75d"], "price": "$20,500", "computers": ["HW3"], "paint": [], "fsd_bought": False, "performance_cars": False}, WANT)
        self.assertEqual(got, {"home": "Boulder, CO", "states_out": ["MT", "ME"], "models": ["Model S", "Model X"], "trims": ["75D"], "price": 20500, "computers": ["3"], "performance_cars": False})
        self.assertEqual(wants.read({"models": ["Model S"]}, WANT), {"home": "Springfield, IL", "states_out": ["MT", "ME"], "models": ["Model S"]})  # no price, no miles
        for bad, word in (({"colour": "red"}, "no rule called colour"), ({"models": ["Roadster"]}, "Roadster"), ({"price": "cheap"}, "number"), ({"paint": ["pink"]}, "pink"), ({"fsd_bought": "yes"}, "true or false"),
                          ({"price_top_car": 30000}, "takes all of these"), ({"years": ["new"]}, "2018"), ({"trims": ["Long Range"]}, "battery trims"), ({"seats": [{}]}, "short names"), ({"home": "Atlantis"}, "town"), ({"states_out": ["Narnia"]}, "states")):
            with self.assertRaisesRegex(S.Problem, word):
                wants.read(bad)

    def test_a_new_site_ranks_by_the_default(self):
        os.remove(self.c + "/config.json")
        sv = self.service()
        self.assertEqual(sv.store.want()["models"], ["Model S", "Model X"])
        self.write({**self.config(), "want_list": "oops"})
        os.utime(self.c + "/config.json", (1, 1))
        self.assertEqual(sv.store.want()["models"], ["Model S", "Model X"])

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

    CARRIED = {"home": "Boulder, CO", "models": ["Model S", "Model X"], "free_supercharging": True, "price": 17500}

    def test_the_list_claude_used_is_carried_over(self):
        page = {"home": "Reno, NV", "states_out": ["MT"], "models": ["Model X"], "years": [], "trims": ["100D"], "performance_cars": False, "free_supercharging": False, "fsd_bought": True, "price": 0, "paint": []}  # as the Preferences page saved one
        kept = {"home": "Reno, NV", "states_out": ["MT"], "models": ["Model X"], "trims": ["100D"], "performance_cars": False, "fsd_bought": True}
        typed, both = {"home": "Boulder, CO", "price": 17500}, {ANN: {"home": "Boulder, CO", "price": 17500}, BOB: page}
        for old, now in (({"connector": {"person": BOB}, "preferences": both}, kept), ({"connector": {"person": ANN}, "preferences": both}, self.CARRIED), ({"preferences": {BOB: page}}, kept),
                         ({"connector": {"person": ANN}, "want": typed, "preferences": {BOB: page}}, self.CARRIED), ({"want": typed}, self.CARRIED), ({"preferences": {}}, None), ({"connector": None, "preferences": 5}, None)):
            self.write(old)
            st = S.Store(self.c, self.d)
            st.db.close()
            self.assertEqual(self.config(), {**old, **({"want_list": now} if now else {})})  # nothing else in the file changes
            self.assertEqual(st.want(), now or st.defaults["want_list"])
        self.write({"preferences": {BOB: page}, "want_list": WANT})
        st = S.Store(self.c, self.d)
        st.db.close()
        self.assertEqual(st.want(), WANT)  # only done once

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

    def test_from_version_2_1(self):
        self.write({"want_list": WANT})
        os.makedirs(self.d)
        db = S.upgrade(self.d + "/cars.db", S.STEPS[:4])
        db.execute("INSERT INTO car(vin,ad,mine,added,updated,answer,reasons,words,answered,touched) VALUES(?,?,?,1,1,'yes','[\"price\"]','Nice',2,2)", (GOOD, json.dumps({"price": 9, "found": "2026-12-01", "seen": "2026-12-01", "ads": []}), '{"price": 8}'))
        db.commit(), db.close()
        c, = self.service().found()
        self.assertEqual((c["vin"], c["ad"]["price"], c["answer"], c["reasons"], c["words"], c["memo"]), (GOOD, 8, "yes", ["price"], "Nice", None))

    def test_links_from_before_are_known(self):
        self.version_one()
        db = sqlite3.connect(self.d + "/cars.db")
        db.execute("UPDATE found SET ad=? WHERE vin=?", (json.dumps({"price": 1, "found": "2026-12-01", "seen": "2026-12-01", "ads": [{"link": "https://example.com/old", "marketplace": None, "seen": "2026-12-01"}]}), GOOD)), db.commit(), db.close()
        sv = self.service()
        self.assertEqual((sv.check({"link": "https://example.com/old/"})["is"], sv.found(link="https://example.com/old")[0]["ad"]["status"]), ("known", "for sale"))

    def test_from_version_one(self):
        self.version_one()
        st = S.Store(self.c, self.d)
        self.addCleanup(st.db.close)
        sv = Service(st)
        self.assertEqual([(c["vin"], c["ad"].get("price"), [p["price"] for p in c["prices"]]) for c in sv.found()], [(GOOD, 19000, [21000, 19000]), (SUV, None, [])])
        self.assertEqual([(c["answer"], c["reasons"]) for c in sv.found()], [(None, []), ("no", [])])  # a dismissed car is one they aren't interested in
        self.assertEqual((st.want(), st.connector()), (self.CARRIED, self.OLD["connector"]))
        self.assertEqual(self.config(), {**{k: v for k, v in self.OLD.items() if k not in S.GONE}, "want_list": self.CARRIED})  # the keys are gone from the file, and nothing else is
        self.assertEqual({r[0] for r in st.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}, {"car", "price", "known", "pair", "sqlite_sequence"})
        copy = [f for f in os.listdir(self.d) if f".before-{len(S.STEPS)}-" in f]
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
        db = S.upgrade(self.d + "/cars.db", S.STEPS + ["ALTER TABLE car ADD COLUMN stars INTEGER"])
        self.assertEqual(db.execute("SELECT vin, stars FROM car").fetchall()[0][:], (PLAIN, None))
        db.close()
        self.assertEqual(len([f for f in os.listdir(self.d) if ".before-" in f]), 1)
        with self.assertRaisesRegex(S.CantStart, "newer version"):
            S.upgrade(self.d + "/cars.db")

    def test_failed_upgrade_changes_nothing(self):
        sv = self.service()
        sv.save_found({"vin": GOOD}, "x")
        sv.store.db.close()
        with self.assertRaisesRegex(S.CantStart, "left exactly as they were"):
            S.upgrade(self.d + "/cars.db", S.STEPS + ["DELETE FROM car; ALTER TABLE nothing ADD COLUMN x"])
        db = S.upgrade(self.d + "/cars.db")
        self.assertEqual(db.execute("SELECT vin FROM car").fetchone()[0], GOOD)
        db.close()

    def test_the_config_is_never_rewritten(self):
        self.write({"want_list": WANT, "my_own_note": "keep me"})
        sv = self.service()
        self.assertEqual(sv.store.settings()["web_port"], 8080)
        sv.store.set_connector(ANN)
        raw = self.config()
        self.assertEqual((raw["my_own_note"], raw["want_list"]), ("keep me", WANT))
        raw["want_list"]["home"] = "Reno, NV"
        time.sleep(0.01)
        self.write(raw)
        self.assertEqual(sv.store.want()["home"], "Reno, NV")
        time.sleep(0.01)
        open(self.c + "/config.json", "w").write("{ oops")
        self.assertEqual(sv.store.want()["home"], "Reno, NV")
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
        return self.web.RequestHandlerClass.svc.store.csrf("user:" + who.lower())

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
        for path in ("/", "/connector", "/api/found", "/.well-known/appspecific/com.tesla.3p.public-key.pem"):
            self.assertEqual(self.ask("GET", path, who=None)[0], 401, path)
        self.assertEqual(self.ask("POST", "/edit", {"car": 1}, who=None)[0], 401)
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
        self.assertIn(f'data-copy="{GOOD}" title="Copy VIN" aria-label="Copy VIN {GOOD}"><span>{GOOD}</span></button>', page)
        self.assertIn('href="https://sc01check.com/" target="_blank" rel="noopener noreferrer">Open SC01 Check</a>', page)
        self.save(vin="BAD1234567")
        row = next(a for a in self.ask("GET", "/")[1].split("<tbody") if "BAD1234567" in a)
        self.assertIn("This VIN can't be right", row)
        self.assertNotIn("sc01check", row)
        self.save(vin=None, link="https://example.com/novin", year=2016)
        self.assertIn('data-focus="vin">Add VIN</button>', self.ask("GET", "/")[1])

    def test_nothing_of_the_tesla_lookups_is_left(self):
        self.save()
        for path in ("/preferences", "/accounts", "/cars", "/car/" + GOOD, "/answers", "/raw/" + GOOD, "/api/me", "/api/cars", "/.well-known/appspecific/com.tesla.3p.public-key.pem"):
            self.assertEqual(self.ask("GET", path)[0], 404, path)
        for path in ("/preferences", "/dismiss", "/lookup", "/try-options", "/accounts/add", "/accounts/register", "/api/lookup"):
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
        self.assertIn('href="https://example.com/a?b=1&amp;c=2" target="_blank" rel="noopener noreferrer nofollow">Real photos and ad on Facebook</a>', page)
        self.assertIn("Real photos and ad on cars.example</a>", page)
        self.assertNotIn("on Craigslist</a>", page)

    def test_dark_and_three_colors(self):
        svc = self.web.RequestHandlerClass.svc
        svc.save_found({"vin": PLAIN, "title_status": "Rebuilt"}, "x")
        st, page, head = self.ask("GET", "/")
        digest = base64.b64encode(hashlib.sha256(re.search("<style>(.*?)</style>", page)[1].encode()).digest()).decode()
        self.assertIn(f"'sha256-{digest}'", head["Content-Security-Policy"])
        for look, label in (("warn", "Title"), ("unk", "FSD, bought"), ("good", "Year")):
            self.assertRegex(page, f'<li class="{look}">.{{0,400}}?<b>{label}')
        self.assertIn("background:#111719", self.ask("GET", "/", who=None)[1])

    def test_a_message_shows_once(self):
        cid = self.save(price=5)["id"]
        r = self.ask("POST", "/edit", {"csrf": self.csrf(), "car": cid, "price": "6"})
        sent = r[2]["Set-Cookie"]
        self.assertEqual((r[0], r[2]["Location"]), (303, f"/#c{cid}"))
        st, page, head = self.ask("GET", "/", Cookie=sent.split(";")[0])
        self.assertIn('role="status">Saved. Claude leaves', page)
        self.assertRegex(head["Set-Cookie"], "^say=; Path=/; Max-Age=0")
        self.assertEqual(sent.split("; ")[1], "Path=/")  # the same path, or the browser would keep the old one
        st, page, head = self.ask("GET", "/", Cookie="say=")
        self.assertNotIn('role="status">Saved', page)
        self.assertIsNone(head["Set-Cookie"])

    def test_table_and_cards(self):
        self.save(price=19000, miles=61234, paint="Red", call="look it up", why="Fits.", location="Chicago, IL", screen_checked=True, link="https://example.com/a", marketplace="eBay")
        self.save(price=18000, seen="2027-01-05"), self.save(vin=SUV, call="skip it"), self.save(vin=PLAIN, not_a_match=True, why="No.")
        st, page, head = self.ask("GET", "/")
        self.assertIsNone(head["Set-Cookie"])
        rows = {v: next(r for r in page.split("<tbody")[1:] if f'data-copy="{v}"' in r) for v in (GOOD, SUV, PLAIN)}
        line, detail = rows[GOOD].split('<tr class="detail"')
        for x in ("61,234", "$18,000", "down $1,000", "Red", ">eBay</a>", GOOD, "For sale", 'aria-label="Drawing in the car&#x27;s paint color"'.replace("&#x27;", "'")):
            self.assertIn(x, line)
        self.assertRegex(line, r"<small>1\d\d mi away</small>")
        self.assertRegex(line, r'<td class="rec" data-cell="call"><span class="good">Look it up</span></td><td class="you">.*</td><td class="notes">.*</td></tr>\s*$')  # the last thing in the row, with their answer
        self.assertIn(" hidden>", detail)
        for x in ("Fits.", "How it measures up", "Drawing, not a photo.", "Open SC01 Check", "Real photos and ad on eBay"):
            self.assertIn(x, detail)
        self.assertIn('<span class="warn">Skip it</span>', rows[SUV])
        self.assertIn('<span class="warn">Not a match</span>', rows[PLAIN])
        st, page, head = self.ask("GET", "/?view=cards")
        self.assertEqual((page.count("<article"), page.count("<tbody")), (3, 0))
        self.assertRegex(head["Set-Cookie"], "^view=cards; Path=/; Max-Age=31536000")
        self.assertIn("<article", self.ask("GET", "/", Cookie="a=b; view=cards")[1])
        for odd in ("x", "table"):
            self.assertIn("<tbody", self.ask("GET", "/", Cookie="view=" + odd)[1])

    def test_claude_keeps_the_want_list(self):
        self.let_in()
        self.assertEqual(self.tool("list_found_cars")["want_list"], WANT)
        out = self.tool("set_want_list", models=["Model X"], price=12000)
        self.assertEqual((out["before"], out["saved"]), (WANT, {"home": "Springfield, IL", "states_out": ["MT", "ME"], "models": ["Model X"], "price": 12000}))
        self.tool("save_found_cars", cars=[{"vin": SUV, "location": "Denver, CO", "price": 9000}, {"vin": GOOD}])
        out = self.tool("set_want_list", home="Boulder, CO", states_out=[], models=["Model X"])
        cars = self.tool("list_found_cars")["cars"]
        self.assertEqual((cars[0]["vin"], cars[0]["home"], out["saved"]), (SUV, "Boulder, CO", {"home": "Boulder, CO", "models": ["Model X"]}))
        self.assertLess(cars[0]["miles_away"], 40)
        for who in ("Ann", "Bob"):
            self.assertEqual([c["vin"] for c in json.loads(self.ask("GET", "/api/found", who=who)[1])["cars"]], [SUV, GOOD])
        self.assertIn("no rule called pric", self.tool("set_want_list", pric=1)["problem"])
        self.assertIn("at least one rule", self.tool("set_want_list")["problem"])
        self.start()  # a restart, as an update does
        self.assertEqual(self.tool("list_found_cars")["want_list"], out["saved"])

    def test_everything_on_the_page_comes_back_to_claude(self):
        """Fails when a field is added to the page and Claude can't read it."""
        self.let_in()
        values = {"year": 2016, "price": 12345, "miles": 54321, "vin": GOOD, "link": "https://example.com/x", "status": "sold", "call": "skip it", "found": "2026-12-01", "seen": "2026-12-02", "model": "Model S", "mcu": "MCU2", "computer": "HW2.5"}
        self.save(price=20000, link="https://example.com/x", seen="2026-12-02", found="2026-12-01")
        cid = self.web.RequestHandlerClass.svc.found()[0]["id"]
        given = {k: values.get(k, "yes" if kind == "yn" else f"my {k}") for k, label, kind in P.EDITS}
        self.assertEqual(self.ask("POST", "/edit", {"csrf": self.csrf(), "car": cid, **given})[0], 303)
        self.ask("POST", "/answer", {"csrf": self.csrf(), "car": cid, "answer": "no", "reasons": "price", "words": "my words"})
        self.assertEqual(json.loads(self.ask("POST", "/note", {"csrf": self.csrf(), "car": cid, "memo": "my own\r\nnote"})[1]), {"memo": "my own\nnote"})
        asked = [dict(answer="no"), dict(answered=True), dict(changed_since="2020-01-01"), dict(vin=GOOD), dict(id=cid), dict(link="https://example.com/x"), dict(dismissed=True)]
        for args in asked:
            car, = self.tool("list_found_cars", **args)["cars"]
            back = {**car["ad"], "vin": car["vin"]}
            self.assertEqual({k: back.get(k) for k in given}, {k: True if v == "yes" else v for k, v in given.items()}, args)
            self.assertEqual({k: car["person"][k] for k in ("answer", "reasons", "note", "own_note")}, {"answer": "no", "reasons": ["price"], "note": "my words", "own_note": "my own\nnote"})
            self.assertEqual(car["person"]["corrected"]["price"], {"now": 12345, "ad_said": 20000})
            for more in ("title", "miles_away", "match", "added", "ad"):
                self.assertTrue(more in car or more == "miles_away", more)
        columns = {"site": "marketplace", "order": "match", "name": "title", "away": "location", "sc": "free_supercharging", "pc": "premium_connectivity", "photo": "screen_checked", "title": "title_status", "answer": "person", "memo": "person", None: "vin"}
        for key, *_ in P.COLUMNS:
            self.assertTrue(columns.get(key, key) in car or columns.get(key, key) in car["ad"], key)
        self.assertEqual([p["price"] for p in self.tool("list_found_cars", id=cid)["cars"][0]["prices"]], [20000])  # the ads' own prices, not the one set by hand
        out = self.tool("list_found_cars")
        self.assertEqual((out["count"], out["answered_no_in_all"]), (0, 1))  # left out by default, and said so
        self.assertNotRegex(json.dumps(out), "csrf|Remote|" + hashlib.sha256(self.KEY.split()[1].encode()).hexdigest())

    def test_reading_only_what_changed(self):
        self.let_in()
        self.tool("save_found_cars", cars=[{"vin": GOOD, "link": "https://example.com/1", "seen": "2026-12-03"}, {"vin": PLAIN, "link": "https://example.com/2", "seen": "2026-12-01"}, {"vin": LATE, "link": "https://example.com/3", "seen": "2026-12-02"}])
        since = self.tool("list_found_cars", changed_since="2020-01-01")
        self.assertEqual(since["count"], 0)
        cid = self.tool("list_found_cars", vin=PLAIN)["cars"][0]["id"]
        self.ask("POST", "/answer", {"csrf": self.csrf(), "car": cid, "answer": "yes"})
        self.assertEqual([c["id"] for c in self.tool("list_found_cars", changed_since=since["now"])["cars"]], [cid])
        self.assertEqual(self.tool("list_found_cars", changed_since="2099-01-01T00:00:00Z")["count"], 0)
        self.assertIn("2026-12-29", self.tool("list_found_cars", changed_since="lately")["problem"])
        old = self.tool("list_found_cars", to_recheck=2)["cars"]
        self.assertEqual([c["checked"] for c in old], ["2026-12-01", "2026-12-02"])
        self.assertEqual(old[0]["ads"], [{"link": "https://example.com/2", "status": "for sale"}])
        self.tool("save_found_cars", cars=[{"id": cid, "status": "gone"}, {"link": "https://example.com/3", "price": 5}])
        self.assertEqual([c["checked"] for c in self.tool("list_found_cars", to_recheck=9)["cars"]][0], "2026-12-03")
        out = self.tool("check_cars", cars=[{"link": "https://example.com/1"}, {"year": 2016, "trim": "85D", "miles": 5}, {"price": "x"}, {"vin": PLAIN}])
        self.assertEqual([c["is"] for c in out["cars"]], ["known", "new", "unreadable", "known"])
        self.assertEqual((out["cars"][3]["cars"][0]["answer"], out["cars"][3]["cars"][0]["status"]), ("yes", "gone"))
        self.assertLess(len(json.dumps(out)), 900)

    def test_interested_or_not(self):
        cid = self.save(price=5)["id"]
        say = lambda **f: self.ask("POST", "/answer", {"csrf": self.csrf(), "car": cid, **f})
        self.assertEqual(json.loads(say(answer="no", reasons="miles", words=" Rust \n ")[1]), {"say": "Not interested: miles. Rust"})
        page = self.ask("GET", "/")[1]
        self.assertRegex(page, f'id="c{cid}" [^>]* hidden>')
        self.assertIn('data-answer="no" aria-pressed="true"', page)
        self.assertEqual(json.loads(say(answer="")[1]), {"say": ""})
        self.assertNotRegex(self.ask("GET", "/")[1], f'id="c{cid}" [^>]* hidden>')
        self.assertEqual([say(answer="x")[0], say(answer="yes", car=99)[0], self.ask("POST", "/answer", {"car": cid, "answer": "yes"})[0]], [400, 400, 409])
        self.assertIsNone(self.web.RequestHandlerClass.svc.found()[0]["answer"])

    def test_my_notes(self):
        self.let_in()
        cid = self.save(price=5)["id"]
        self.assertIn('<td class="notes"><button type="button" class="memo none" data-do="note" title="Add a note">Add note</button></td></tr>', self.ask("GET", "/")[1])
        since = self.tool("list_found_cars", changed_since="2020-01-01")
        self.assertEqual(since["count"], 0)
        x = 'Call <b>them</b> "today"'
        self.assertEqual(json.loads(self.ask("POST", "/note", {"csrf": self.csrf(), "car": cid, "memo": x})[1]), {"memo": x})
        for path in ("/", "/?view=cards"):
            page = self.ask("GET", path)[1]
            self.assertIn("Call &lt;b&gt;them&lt;/b&gt;", page)
            self.assertNotIn("<b>them", page)
            self.assertNotRegex(page, f'id="c{cid}" [^>]* hidden>')
        car, = self.tool("list_found_cars", changed_since=since["now"])["cars"]
        self.assertEqual({k: v for k, v in car["person"].items() if k != "last_change"}, {"own_note": x})  # a note, and no answer
        self.assertEqual(self.tool("list_found_cars", answered=True)["count"], 0)
        self.tool("save_found_cars", cars=[{"id": cid, "own_note": "changed", "memo": "changed"}])
        self.start()
        self.assertEqual(self.tool("list_found_cars")["cars"][0]["person"]["own_note"], x)
        self.assertEqual(self.ask("POST", "/note", {"csrf": "x", "car": cid, "memo": ""})[0], 409)
        self.assertEqual(self.ask("POST", "/note", {"csrf": self.csrf(), "car": 99, "memo": "x"})[0], 400)
        self.ask("POST", "/note", {"csrf": self.csrf(), "car": cid, "memo": "  "})
        self.assertIsNone(self.web.RequestHandlerClass.svc.found()[0]["memo"])

    def test_same_or_not_on_the_page(self):
        a, b = self.save(vin=None, link="https://example.com/1", year=2016, trim="90D", paint="Red", miles=50100, location="Reno, NV", model="Model S")["id"], self.save(vin=PLAIN, trim="90D", miles=50000, location="Reno, NV")["id"]
        page = self.ask("GET", "/")[1]
        self.assertEqual((page.count("Maybe the same car as"), page.count("Same car?")), (2, 2))
        self.assertEqual(self.ask("POST", "/same", {"csrf": self.csrf(), "car": a, "other": b, "do": "same"})[2]["Location"], f"/#c{b}")
        self.assertEqual(len(self.web.RequestHandlerClass.svc.found()), 1)
        self.assertIn("isn", self.ask("GET", "/", Cookie=self.ask("POST", "/same", {"csrf": self.csrf(), "car": a, "other": b, "do": "same"})[2]["Set-Cookie"].split(";")[0])[1])

    def test_a_fresh_start(self):
        """Empty folders, then everything the person has to do: open the page and let Claude in."""
        self.c, self.d = self.tmp.name + "/new/config", self.tmp.name + "/new/data"
        store = S.Store(self.c, self.d)
        store.db.close()
        self.write({**self.config(), "web_port": 0})
        self.start()
        page = self.ask("GET", "/")[1]
        self.assertIn("No cars yet", page)
        self.assertIn('href="/connector">Let Claude in</a>', page)
        self.let_in()
        self.assertIn("Claude is let in", self.ask("GET", "/")[1])
        self.assertEqual(self.tool("set_want_list", **WANT)["saved"], WANT)
        self.assertEqual(self.tool("save_found_cars", cars=[{"vin": GOOD}])["added"], [GOOD])
        self.assertNotIn("preferences", self.config())

    def test_claude_takes_a_fact_back(self):
        self.let_in()
        self.save(fsd=False, free_supercharging=False)
        got = self.tool("save_found_cars", cars=[{"id": 1, "fsd": None, "vin": None}])["cars"][0]
        self.assertEqual((got["cleared"], list(got["not_cleared"])), (["fsd"], ["vin"]))
        self.assertNotIn("fsd", self.tool("list_found_cars", id=1)["cars"][0]["ad"])
        props = next(t for t in self.rpc("tools/list")[1]["result"]["tools"] if t["name"] == "save_found_cars")["inputSchema"]["properties"]["cars"]["items"]["properties"]
        self.assertEqual({k for k, p in props.items() if "null" not in p["type"]}, {"id", "vin", "link", "found", "seen", "status"})
        self.assertIn(None, props["call"]["enum"])

    def test_forms_from_elsewhere_are_refused(self):
        self.save()
        for h in ({"Origin": "https://evil.example"}, {"Sec_Fetch_Site": "cross-site"}):
            for path in ("/answer", "/note", "/edit", "/same"):
                self.assertEqual(self.ask("POST", path, {"car": 1, "answer": "no", "price": 5, "csrf": self.csrf()}, **h)[0], 403)
        self.ask("POST", "/edit", {"car": 1, "price": 5, "csrf": self.csrf("Bob")})
        self.assertEqual(self.web.RequestHandlerClass.svc.found()[0]["by_hand"], {})

    def test_hostile_ad_text(self):
        x = '"><script>alert(1)</script>'
        svc = self.web.RequestHandlerClass.svc
        svc.save_found({"vin": GOOD, "trim": x, "paint": x, "note": x, "seller": x, "marketplace": x, "why": x, "location": x, "link": 'https://example.com/"onmouseover="x'}, x)
        for path in ("/", "/?view=cards"):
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
        self.assertEqual([t["name"] for t in self.rpc("tools/list")[1]["result"]["tools"]], ["save_found_cars", "check_cars", "list_found_cars", "set_want_list"])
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
                for path in ("/", "/connector", "/api/found", "/nothing", "/mcp/"):
                    st, page, _ = self.ask("GET", path, who=who, Authorization=auth)
                    self.assertEqual((st, GOOD in page), (403, False), (auth, who, path))
                for path in ("/answer", "/note", "/edit", "/same", "/connector"):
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
