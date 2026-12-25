"""Keep city history and geographic coverage independent of live services."""

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import re
import sys
import xml.etree.ElementTree as ET

from flag_counter import generations, read_json

HERE = Path(__file__).parent
SHANGHAI = timezone(timedelta(hours=8))
SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])


def merge_flags(earlier, later):
    """Keep first observations and published marker choices across checkpoints."""
    codes = set(earlier.get("countries", [])) | set(later.get("countries", []))
    seen, cities = {}, {}
    for record in (earlier, later):
        for code, stamp in record.get("first_seen", {}).items():
            observed = datetime.fromisoformat(stamp)
            if code not in codes or observed.tzinfo is None:
                raise ValueError("Invalid Flag Counter observation")
            if code not in seen or observed < datetime.fromisoformat(seen[code]):
                seen[code] = stamp
        for code, city in record.get("representatives", {}).items():
            if code not in seen or not isinstance(city, str) or not city.strip():
                raise ValueError("Invalid representative city")
            if code in cities and city != cities[code]:
                raise ValueError("Conflicting representative cities")
            cities[code] = city
    return {"countries": sorted(codes), "first_seen": seen, "representatives": cities}


def coverage(settings, state, output, now=None):
    """Only verified counter data starts the clock for a new representative."""
    config = settings["flag_counter"]
    flags = merge_flags({}, state.get("flag_counter", {}))
    codes = set(config["countries"]) | set(flags["countries"])
    codes.update(key.split("|", 1)[0] for key in state["display_totals"])
    snapshot = output / "flag-counter.json"
    if snapshot.exists():
        try:
            saved = read_json(snapshot)
            generations(saved)
        except (ValueError, KeyError, OSError, TypeError):
            print("::warning::Ignoring an invalid Flag Counter archive.")
        else:
            codes.update(saved["countries"])
            stamp = (now or datetime.now(SHANGHAI)).isoformat()
            initial = config.get("initial_first_seen", {})
            for code in saved["countries"]:
                if code not in config["countries"] and code != "ZZ":
                    flags["first_seen"].setdefault(code, initial.get(code, stamp))
    flags["countries"] = sorted(code for code in codes if re.fullmatch("[A-Z]{2}", code)
                                and code != "ZZ")
    return flags


def validate(state, settings):
    source = {k: settings[k] for k in ("property_id", "hostname", "start_date")}
    if state["source"] != source:
        raise ValueError("GA4 source changed. Preserve the original city archive.")
    date.fromisoformat(state["through"])
    for field in ("archived", "totals", "display_totals"):
        for key, n in state[field].items():
            if not re.fullmatch(r"(?:[A-Z]{2}|\?\?)\|.*", key) or type(n) is not int or n <= 0:
                raise ValueError("Invalid archived city count")
    if not Counter(state["archived"]) <= Counter(state["totals"]) <= Counter(state["display_totals"]):
        raise ValueError("Inconsistent city archive")


def load_state(settings, output):
    """Read the last checkpoint and refuse silent resets or a change of source."""
    latest = output / "cities.json"
    dated = max((output / "cities").glob("????-??-??.json"), default=None)
    if not latest.exists() and not dated:
        raise ValueError("Missing cities.json and checkpoints. Restore the visitor-map branch.")
    prior = read_json(HERE / "cities-baseline.json")
    for path in (dated, latest):
        if not path or not path.exists():
            continue
        state = read_json(path)
        state.setdefault("display_totals", state["totals"].copy())
        validate(state, settings)
        if (state["through"] < prior["through"]
                or Counter(prior["archived"]) - Counter(state["archived"])
                or Counter(prior.get("display_totals", prior["totals"])) - Counter(state["display_totals"])):
            raise ValueError("A city checkpoint went backwards. Inspect the archive.")
        state["flag_counter"] = merge_flags(prior.get("flag_counter", {}),
                                            state.get("flag_counter", {}))
        prior = state
    prior["flag_counter"] = coverage(settings, prior, output)
    return prior


def markers(root):
    return {dot.findtext(SVG + "title"): float(dot.get("r"))
            for dot in root.iter(SVG + "circle")}


def publish(output, settings, state, image, today):
    """Validate a complete image and checkpoint before staging either for Git."""
    validate(state, settings)
    previous = output / "world.svg"
    root = ET.fromstring(image)
    points = markers(root)
    if not points or None in points or len(points) != len(root.findall(SVG + "circle")):
        raise ValueError("Empty map or missing marker labels")
    if previous.exists():
        old = markers(ET.parse(previous).getroot())
        if any(points.get(name, 0) < radius for name, radius in old.items()):
            raise ValueError("Missing or smaller historical markers. Keeping the last map.")
    history = output / "cities"
    history.mkdir(exist_ok=True)
    data = json.dumps(state, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    (history / (today.isoformat() + ".json")).write_text(data, encoding="utf-8")
    (output / "cities.json").write_text(data, encoding="utf-8")
    previous.write_bytes(image)


def sync(output):
    """Refresh only the coverage label, even when Google authentication is down."""
    settings = read_json(HERE / "settings.json")
    state = load_state(settings, output)
    path = output / "world.svg"
    if not path.is_file():
        print("::warning::Missing map image. Rebuild it from the city archive.")
        return
    image = path.read_bytes()
    root = ET.fromstring(image)
    if len(root.findall(SVG + "g[@id='statistics']/" + SVG + "text[@class='value']")) > 2:
        # Upgrade the initial three-column export only if every marker matches.
        bundled = (HERE.parents[1] / "assets/visitor-map/archive.svg").read_bytes()
        if markers(ET.fromstring(bundled)) == markers(root):
            image = bundled
            root = ET.fromstring(image)
    values = root.findall(SVG + "g[@id='statistics']/" + SVG + "text[@class='value']")
    if len(values) < 2 or int(values[0].text.replace(",", "")) != len(markers(root)):
        raise ValueError("Check the saved map summary")
    previous = int(values[1].text.replace(",", ""))
    regions = len(state["flag_counter"]["countries"])
    if regions < previous:
        raise ValueError("Missing country coverage. Inspect the archive.")
    if regions != previous:
        values[1].text = f"{regions:,}"
        root.find(SVG + "title").text = f"{values[0].text} Mapped cities, {regions:,} Countries / regions"
    image = (ET.tostring(root, encoding="utf-8", xml_declaration=True)
             if regions != previous else image)
    publish(output, settings, state, image, datetime.now(SHANGHAI).date())


if __name__ == "__main__":
    sync(Path(sys.argv[1]))
