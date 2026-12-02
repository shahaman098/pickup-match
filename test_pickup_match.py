from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from itertools import product
import json
from pathlib import Path
import random
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pickup_match import Offer, Site, Window, match_offers, offer, read_rows, site
from pickup_web import PickupHandler


BASE = datetime(2026, 11, 27, 10, tzinfo=timezone.utc)


def time_at(minutes):
    return BASE + timedelta(minutes=minutes)


def during(start, end):
    return Window(time_at(start), time_at(end))


def exhaustive_grid(offers, sites):
    """An independent minute-grid checker for small integer-minute fixtures."""
    choices = []
    for donation in offers:
        options = [None]
        for index, recipient in enumerate(sites):
            if recipient.zone != donation.zone or donation.category not in recipient.categories:
                continue
            for start in range(7):
                end = start + donation.collection_minutes
                if (donation.window.opens_at <= time_at(start) and time_at(end) <= donation.window.closes_at
                        and recipient.window.opens_at <= time_at(start) and time_at(end) <= recipient.window.closes_at):
                    options.append((index, start, end, donation.quantity))
        choices.append(options)

    best = (0, 0)
    for selection in product(*choices):
        filled = [item for item in selection if item is not None]
        valid = True
        for index, recipient in enumerate(sites):
            intervals = sorted((start, end, qty) for i, start, end, qty in filled if i == index)
            if (sum(item[2] for item in intervals) > recipient.capacity
                    or any(a[1] > b[0] for a, b in zip(intervals, intervals[1:]))):
                valid = False
                break
        if valid:
            best = max(best, (sum(item[3] for item in filled), len(filled)))
    return best


class MatchTests(unittest.TestCase):
    def assert_feasible(self, report, offers, sites):
        rows = {item.id: item for item in offers}
        recipients = {item.id: item for item in sites}
        self.assertEqual(len({item["offer_id"] for item in report["matches"]}), len(report["matches"]))
        for match in report["matches"]:
            donation = rows[match["offer_id"]]
            recipient = recipients[match["site_id"]]
            start = datetime.fromisoformat(match["collection_start"])
            end = datetime.fromisoformat(match["collection_end"])
            self.assertEqual(donation.zone, recipient.zone)
            self.assertIn(donation.category, recipient.categories)
            for window in (donation.window, recipient.window):
                self.assertLessEqual(window.opens_at, start)
                self.assertLessEqual(end, window.closes_at)
            self.assertEqual(end - start, timedelta(minutes=donation.collection_minutes))
        for recipient in sites:
            intervals = sorted((datetime.fromisoformat(item["collection_start"]),
                                datetime.fromisoformat(item["collection_end"]), item["quantity"])
                               for item in report["matches"] if item["site_id"] == recipient.id)
            self.assertLessEqual(sum(item[2] for item in intervals), recipient.capacity)
            for first, second in zip(intervals, intervals[1:]):
                self.assertLessEqual(first[1], second[0])

    def test_routes_flexible_offer_away_from_scarce_receiving_site(self):
        data = json.loads(Path(__file__).with_name("competition-demo.json").read_text())
        report = match_offers(read_rows(data, "offers", offer), read_rows(data, "sites", site))
        self.assertTrue(report["optimal"])
        self.assertEqual(report["matched_quantity"], 22)
        self.assertEqual(report["unmatched"], [])
        assignment = {row["offer_id"]: row for row in report["matches"]}
        self.assertEqual(assignment["bread-flex"]["site_id"], "community-centre")
        first, second = assignment["market-produce"], assignment["orchard-produce"]
        self.assertEqual(first["site_id"], second["site_id"])
        self.assertLessEqual(datetime.fromisoformat(first["collection_end"]), datetime.fromisoformat(second["collection_start"]))

    def test_window_exhausted_even_when_site_has_remaining_capacity(self):
        offers = [Offer(key, "north", "produce", qty, 3, during(0, 3))
                  for key, qty in [("larger", 2), ("smaller", 1)]]
        sites = [Site("pantry", "north", frozenset({"produce"}), 5, during(0, 6))]
        result = match_offers(offers, sites)
        self.assertEqual(result["matched_quantity"], 2)
        self.assertEqual(result["unmatched"][0]["reason"], "no_available_receiving_slot")

    def test_equal_quantity_prefers_more_offers(self):
        offers = [Offer(key, "north", "produce", qty, 2, during(0, close))
                  for key, qty, close in [("large", 4, 2), ("small-a", 2, 6), ("small-b", 2, 6)]]
        sites = [Site("pantry", "north", frozenset({"produce"}), 4, during(0, 6))]
        result = match_offers(offers, sites)
        self.assertTrue(result["optimal"])
        self.assertEqual(result["matched_quantity"], 4)
        self.assertEqual([row["offer_id"] for row in result["matches"]], ["small-a", "small-b"])

    def test_state_limit_returns_feasible_incumbent_and_labels_it(self):
        data = json.loads(Path(__file__).with_name("competition-demo.json").read_text())
        result = match_offers(read_rows(data, "offers", offer), read_rows(data, "sites", site), state_limit=0)
        self.assertFalse(result["optimal"])
        self.assertEqual(result["matched_quantity"], 12)

    def test_web_comparison_and_closure_replan_without_changing_base_input(self):
        fixture = Path(__file__).with_name("competition-demo.json").read_bytes()
        data = json.loads(fixture)
        offers, sites = read_rows(data, "offers", offer), read_rows(data, "sites", site)

        class QuietHandler(PickupHandler):
            def log_message(self, format, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            thread.start()
            try:
                def request_plan(closed_site=None, payload=fixture):
                    query = "?" + urlencode({"closed_site": closed_site}) if closed_site is not None else ""
                    url = f"http://127.0.0.1:{server.server_port}/plan{query}"
                    request = Request(url, data=payload, headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=3) as response:
                        return json.load(response)

                base = request_plan()
                removed = request_plan("community-centre")
                self.assertEqual(request_plan(), base)
                only_site = {**data["sites"][0], "id": "Küche + Pantry & Co."}
                single_site = json.dumps({**data, "sites": [only_site]}).encode("utf-8")
                all_closed = request_plan(only_site["id"], single_site)
                with self.assertRaises(HTTPError) as error:
                    request_plan("missing")
                with error.exception as response:
                    self.assertEqual(response.code, 400)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(base["plan"], match_offers(offers, sites))
        self.assertNotIn("closed_site", base)
        self.assertEqual(base["first_fit"]["plan"]["matched_quantity"], 12)
        self.assert_feasible(base["first_fit"]["plan"], offers, sites)
        self.assertEqual(removed["plan"]["matched_quantity"], 14)
        self.assertEqual(removed["closed_site"], {"id": "community-centre", "capacity": 10})
        self.assertEqual([item["offer_id"] for item in removed["plan"]["unmatched"]], ["bread-flex"])
        self.assertNotIn("community-centre", removed["plan"]["remaining_site_capacity"])
        self.assert_feasible(removed["plan"], offers, [item for item in sites if item.id != "community-centre"])
        self.assertEqual(all_closed["closed_site"], {"id": only_site["id"], "capacity": only_site["capacity"]})
        self.assertEqual(all_closed["sites"], [])
        self.assertEqual(all_closed["plan"], match_offers(offers, []))

    def test_independent_sites_allow_exact_planning_above_zone_offer_limit(self):
        data = json.loads(Path(__file__).with_name("multi-site-demo.json").read_text())
        offers = read_rows(data, "offers", offer)
        sites = read_rows(data, "sites", site)
        self.assertEqual(len(offers), 18)
        result = match_offers(offers, sites)
        self.assertTrue(result["optimal"])
        self.assertEqual(result["matched_quantity"], 132)
        self.assertEqual(len(result["matches"]), 18)
        self.assertEqual(result["unmatched"], [])
        self.assert_feasible(result, offers, sites)

    def test_components_share_the_zone_search_budget(self):
        data = json.loads(Path(__file__).with_name("multi-site-demo.json").read_text())
        offers = read_rows(data, "offers", offer)
        sites = read_rows(data, "sites", site)
        first = "site-01-"
        first_offers = [row for row in offers if row.id.startswith(first)]
        first_sites = [row for row in sites if row.id.startswith(first)]
        budget = next(limit for limit in range(1, 25)
                      if match_offers(first_offers, first_sites, state_limit=limit)["optimal"])
        prefix = ("site-01-", "site-02-")
        both_offers = [row for row in offers if row.id.startswith(prefix)]
        both_sites = [row for row in sites if row.id.startswith(prefix)]
        result = match_offers(both_offers, both_sites, state_limit=budget)
        self.assertFalse(result["optimal"])
        self.assertEqual(result["matched_quantity"], 34)
        self.assert_feasible(result, both_offers, both_sites)

    def test_separate_time_windows_share_site_capacity(self):
        offers = [
            Offer("early", "north", "produce", 2, 2, during(0, 2)),
            Offer("late", "north", "produce", 2, 2, during(4, 6)),
        ]
        sites = [Site("pantry", "north", frozenset({"produce"}), 2, during(0, 6))]
        result = match_offers(offers, sites)
        self.assertTrue(result["optimal"])
        self.assertEqual(result["matched_quantity"], 2)
        self.assertEqual(len(result["matches"]), 1)
        self.assert_feasible(result, offers, sites)

    def test_matches_independent_optimum_on_40_small_scenarios(self):
        for seed in range(40):
            source = random.Random(seed)
            sites = [Site(str(i), "north", frozenset({"produce"} if i == 0 else {"produce", "ambient"}),
                          source.randrange(2, 7), during(source.randrange(2), 6)) for i in range(2)]
            offers = [Offer(str(i), "north", source.choice(["produce", "ambient"]), source.randrange(1, 5),
                            source.randrange(1, 4), during(source.randrange(4), source.randrange(4, 7)))
                      for i in range(4)]
            with self.subTest(seed=seed):
                result = match_offers(offers, sites)
                self.assertTrue(result["optimal"])
                self.assertEqual((result["matched_quantity"], len(result["matches"])), exhaustive_grid(offers, sites))
                self.assert_feasible(result, offers, sites)
