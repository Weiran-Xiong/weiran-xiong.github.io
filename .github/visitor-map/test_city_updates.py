"""Check rolling totals without accessing a live Analytics property."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import unittest

from google.analytics.data_v1beta import RunReportResponse

from analytics2map.geo_lookup import GeoNamesLookup

from build import city_points, marker_weights, report, update

SETTINGS = dict(start_date="2026-12-01", hostname="example.org", property_id="1234")
TODAY = date(2027, 1, 1)


class CityUpdateTests(unittest.TestCase):
    def test_city_revision_and_recovery(self):
        before = update(SETTINGS, None, TODAY, lambda a, b: Counter() if b < TODAY else
                        Counter({"CN|Guangzhou": 15, "CN|Shanghai": 6}))
        revised = update(SETTINGS, before, TODAY, lambda a, b: Counter({"CN|Guangzhou": 22}))
        self.assertEqual(revised["display_totals"]["CN|Shanghai"], 6)
        self.assertNotIn("CN|Shanghai", revised["totals"])
        corrected = Counter({"CN|Guangzhou": 22, "CN|Shanghai": 7})
        after = update(SETTINGS, revised, TODAY, lambda a, b: corrected)
        self.assertEqual(after["display_totals"], corrected)
        self.assertEqual(after["archived"], {})
        with self.assertRaises(ValueError):
            update(SETTINGS, after, TODAY, lambda a, b: Counter())

    def test_missed_runs_and_year_boundary(self):
        visits = {TODAY - timedelta(days=2): 8, TODAY: 3, TODAY + timedelta(days=50): 2}

        def fetch(a, b):
            return Counter({"CA|Toronto": sum(n for d, n in visits.items() if a <= d <= b)})

        state = update(SETTINGS, None, TODAY, fetch)
        later = TODAY + timedelta(days=51)
        state = update(SETTINGS, state, later, fetch)
        self.assertEqual(state["totals"], {"CA|Toronto": 13})
        self.assertEqual(state["display_totals"], state["totals"])
        self.assertEqual(update(SETTINGS, state, later, fetch), state)
        with self.assertRaises(ValueError):
            update(dict(SETTINGS, property_id="4321"), state, later, fetch)

    def test_incomplete_response(self):
        class Client:
            def run_report(self, request):
                return RunReportResponse(metadata={"data_loss_from_other_row": True})

        with self.assertRaises(RuntimeError):
            report(Client(), SETTINGS, TODAY, TODAY)


class RepresentativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lookup = GeoNamesLookup()
        cls.lookup._country_centroids.clear()
        cls.countries = cls.lookup.gc.get_countries()
        cls.lookup._country_index.update({code.lower(): code for code in cls.countries})

    def setUp(self):
        self.due = datetime(2027, 1, 1, 10, 16, 24, tzinfo=timezone.utc)
        self.flags = {"countries": ["TW"], "first_seen": {"TW": "2026-12-30T18:16:24+08:00"},
                      "representatives": {}}

    def weights(self, totals, now=None):
        return marker_weights(totals, self.flags, {}, self.lookup, now or self.due)

    def test_exact_delay_and_repeat_runs(self):
        totals = {"TW|": 1}
        self.assertEqual(self.weights(totals, self.due - timedelta(seconds=1)), totals)
        self.assertEqual(self.weights(totals)["TW|Taipei"], 1)
        self.assertEqual(self.weights(totals, self.due + timedelta(days=3))["TW|Taipei"], 1)
        self.assertEqual(totals, {"TW|": 1})

    def test_named_city_prevents_fallback(self):
        self.assertEqual(self.weights({"TW|Tainan": 1}), {"TW|Tainan": 1})
        self.assertFalse(self.flags["representatives"])

    def test_later_taipei_views_merge_and_new_taipei_stays_separate(self):
        self.weights({})
        totals = {"TW|Taipei City": 1, "TW|Taipei": 2, "TW|New Taipei": 1}
        for _ in range(2):
            points = city_points(self.weights(totals), self.lookup, self.countries)
            self.assertEqual(len(points), 2)
            self.assertEqual(points["TW", "taipei"][1], 4)
            self.assertEqual(points["TW", "new taipei city"][1], 1)
            self.assertEqual(totals["TW|Taipei"], 2)

    def test_another_region_and_existing_marker(self):
        self.flags["countries"].append("FR")
        self.flags["first_seen"]["FR"] = self.flags["first_seen"]["TW"]
        display = marker_weights({}, self.flags, {"TW|Tainan": 1}, self.lookup, self.due)
        self.assertEqual(display, {"TW|Tainan": 1, "FR|Paris": 1})


if __name__ == "__main__":
    unittest.main(buffer=True)
