"""Offline checks for the public Flag Counter archive."""

from datetime import date
from itertools import product
from pathlib import Path
from string import ascii_uppercase
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from flag_counter import archive, collect, read_json, recover, validate, verified_report
from restore import render

DAY = date(2026, 12, 31)
BASE = dict(id="test", as_of=DAY.isoformat(), visitors=3, pageviews=5, countries={"US": 2, "GB": 1})


def page(first, size, rows):
    html = f"Countries {first} - {first + len(rows) - 1} of {size}."
    for code, count in rows:
        html += (f"<tr><td><font>{count}</font></td><td>"
                 f"<a href=/detail30/{code.lower()}/test>Chart</a></td></tr>")
    return html


def totals(views, visitors):
    return (f"<a href=/countries/test/>Details</a>This counter has been viewed "
            f"{views:,}\n times by {visitors:,} visitors!")


class CounterTests(unittest.TestCase):
    def test_all_pages_and_standalone_image(self):
        codes = ["".join(pair) for pair in product(ascii_uppercase, repeat=2)][:255]
        rows = [(code, "1,000") for code in codes]
        pages = {"/more30/test/": totals(300000, 255000)}
        for number, start in enumerate(range(0, 255, 50), 1):
            path = "/countries/test/" + (str(number) if number > 1 else "")
            pages[path] = page(start + 1, 255, rows[start:start + 50])
        result = collect("test", DAY, pages.__getitem__)
        validate(result, "test")
        self.assertEqual(result["countries"], dict.fromkeys(codes, 1000))
        svg = ET.fromstring(render(result))
        self.assertEqual(len(svg.findall("{*}g")), 255)
        self.assertFalse(svg.findall(".//{*}image"))

    def test_incomplete_or_wrong_counter(self):
        first = page(1, 2, [("GB", 1)])
        pages = {"/countries/test/": first, "/countries/test/2": page(2, 2, [("US", 2)]),
                 "/more30/test/": totals(5, 3)}
        self.assertEqual(collect("test", DAY, pages.__getitem__), BASE)
        for path, html in [
            ("/countries/test/", ""),
            ("/countries/test/", first.replace("detail30/gb/test", "detail30/gb/other")),
            ("/countries/test/2", first),
            ("/countries/test/2", page(2, 2, [("GB", 2)])),
            ("/countries/test/2", page(2, 3, [("US", 2)])),
            ("/more30/test/", totals(5, 3).replace("test", "other")),
            ("/more30/test/", "No data"),
        ]:
            with self.subTest(path=path, html=html), self.assertRaises(ValueError):
                collect("test", DAY, {**pages, path: html}.__getitem__)

    @patch("flag_counter.time.sleep")
    @patch("flag_counter.fetch")
    def test_retry_reads_fresh_country_list_and_lifetime_header(self, fetch, sleep):
        first = page(1, 1, [("US", 2)])
        second = page(1, 2, [("GB", 1), ("US", 2)])
        fetch.side_effect = [first, totals(5, 3), TimeoutError(), second, totals(5, 3)]
        result = verified_report({"id": "test", "server": "s01"})
        self.assertEqual(result["countries"], BASE["countries"])
        self.assertEqual((result["visitors"], result["pageviews"]), (3, 5))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [
            "/countries/test/", "/more30/test/", "/countries/test/1",
            "/countries/test/1", "/more90/test/1"])
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 20])

    @patch("flag_counter.time.sleep")
    @patch("flag_counter.fetch")
    def test_all_reports_fail(self, fetch, sleep):
        fetch.side_effect = [page(1, 1, [("GB", 1)]), totals(5, 3)] * 4
        with self.assertRaisesRegex(ValueError, "country sum 1, visitors 3"):
            verified_report({"id": "test", "server": "s01"})
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 20, 60])

    def test_recovery_never_replaces_a_newer_snapshot(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            checkpoint = dict(BASE, as_of="2027-01-01", pageviews=6)
            with self.assertRaises(ValueError):
                recover(root, BASE, checkpoint)
            archive(root, BASE, BASE)
            with self.assertRaises(ValueError):
                recover(root, BASE, dict(checkpoint, pageviews=4))
            recover(root, BASE, checkpoint)
            self.assertEqual(read_json(root / "flag-counter/2027-01-01.json"), checkpoint)
            for day in ["2027-01-01", "2027-01-02"]:
                newer = dict(checkpoint, as_of=day, pageviews=7)
                archive(root, newer, BASE)
                recover(root, BASE, checkpoint)
                self.assertEqual(read_json(root / "flag-counter.json"), newer)
                self.assertEqual(read_json(root / "flag-counter/2027-01-01.json")["pageviews"], 7)

    def test_reset_does_not_overwrite_files(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            archive(root, BASE, BASE)
            saved = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
            for fields in [
                dict(id="other"), dict(as_of="2026-12-30"), dict(pageviews=4),
                dict(visitors=0, pageviews=0, countries={}), dict(visitors=2),
                dict(countries={"GB": 3}), dict(countries={"US": 1, "GB": 2}),
                dict(countries={"US": 2, "GB": 2}),
            ]:
                with self.subTest(fields=fields), self.assertRaises(ValueError):
                    archive(root, {**BASE, **fields}, BASE)
                self.assertEqual(saved, {p: p.read_bytes() for p in root.rglob("*") if p.is_file()})

    def test_year_boundary_and_repeated_runs(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            archive(root, BASE, BASE)
            newer = dict(BASE, as_of="2027-01-01", pageviews=6, visitors=4,
                         countries={"US": 2, "GB": 1, "FR": 1})
            archive(root, newer, BASE)
            archive(root, newer, BASE)
            history = root / "flag-counter"
            self.assertEqual(read_json(history / "2026-12-31.json"), BASE)
            self.assertEqual(read_json(history / "2027-01-01.json"), newer)
            self.assertEqual(read_json(root / "flag-counter.json"), newer)
            (root / "flag-counter.json").unlink()
            with self.assertRaises(ValueError):
                archive(root, dict(BASE, as_of="2027-01-02"), BASE)

    def test_three_generations_retries_and_rollback(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            archive(root, BASE, BASE)
            second = dict(id="next", as_of="2027-01-01", visitors=2, pageviews=4,
                          countries={"US": 1, "CA": 1})
            third = dict(id="third", as_of="2027-01-01", visitors=1, pageviews=3,
                         countries={"GB": 1})
            for row in (second, second, third, third):
                saved = archive(root, row, BASE, row["id"])
            self.assertEqual(saved["countries"], {"US": 3, "GB": 2, "CA": 1})
            self.assertEqual((saved["visitors"], saved["pageviews"]), (6, 12))
            self.assertEqual(saved["generations"], [BASE, second, third])
            saved = archive(root, dict(third, as_of="2027-01-02", pageviews=5), BASE, "third")
            self.assertEqual(saved["pageviews"], 14)
            with self.assertRaises(ValueError):
                archive(root, dict(third, as_of="2027-01-03"), BASE, "third")
            self.assertEqual(read_json(root / "flag-counter.json"), saved)
            saved = archive(root, dict(second, as_of="2027-01-03"), BASE, "next")
            self.assertEqual(saved["pageviews"], 14)
            self.assertEqual(len(saved["generations"]), 3)

    def test_damaged_history_stops_rollover(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            archive(root, BASE, BASE)
            saved = archive(root, dict(BASE, id="second"), BASE, "second")
            (root / "flag-counter.json").write_text('{"id":"second"}', encoding="utf-8")
            with self.assertRaises((KeyError, ValueError)):
                archive(root, dict(BASE, id="third"), BASE, "third")
            self.assertEqual(read_json(root / "flag-counter" / "2026-12-31.json"), saved)


if __name__ == "__main__":
    unittest.main(buffer=True)
