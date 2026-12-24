"""Offline tests for independent map checkpoints and coverage."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

from flag_counter import archive, read_json
from map_history import HERE, SVG, load_state, markers, publish, sync


class MapHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = read_json(HERE / "settings.json")
        self.base = read_json(HERE / "flag-counter-baseline.json")
        self.cities = self.root / "cities.json"
        self.cities.write_bytes((HERE / "cities-baseline.json").read_bytes())
        self.svg = self.root / "world.svg"
        self.svg.write_bytes((HERE.parents[1] / "assets/visitor-map/archive.svg").read_bytes())

    def test_coverage_without_ga(self):
        before = read_json(self.cities)
        points = markers(ET.parse(self.svg).getroot())
        for counter, code in (("next", "CA"), ("third", "FR")):
            snap = dict(id=counter, as_of=self.base["as_of"], countries={code: 1},
                        visitors=1, pageviews=1)
            archive(self.root, snap, self.base, counter)
            sync(self.root)
        state = read_json(self.cities)
        for field in ("archived", "totals", "through", "source"):
            self.assertEqual(state[field], before[field])
        countries = set(before["flag_counter"]["countries"]) | {"CA", "FR"}
        self.assertEqual(set(state["flag_counter"]["countries"]), countries)
        root = ET.parse(self.svg).getroot()
        self.assertEqual(markers(root), points)
        self.assertIn(f"{len(countries)} Countries / regions", root.findtext(SVG + "title"))
        (self.root / "flag-counter.json").write_text("invalid", encoding="utf-8")
        self.cities.unlink()
        sync(self.root)
        self.assertEqual(read_json(self.cities), state)

    def test_missing_marker_rejected(self):
        state = load_state(self.settings, self.root)
        image = self.svg.read_bytes()
        root = ET.fromstring(image)
        root.remove(root.find(SVG + "circle"))
        with self.assertRaises(ValueError):
            publish(self.root, self.settings, state, ET.tostring(root), date.today())
        self.assertEqual(self.svg.read_bytes(), image)
        self.assertFalse((self.root / "cities").exists())

    def test_missing_history_is_not_reinitialized(self):
        self.cities.unlink()
        with self.assertRaises(ValueError):
            sync(self.root)


if __name__ == "__main__":
    unittest.main(buffer=True)
