"""Merge GA4 city totals into an archive and draw the public analytics2map SVG."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise
from math import log1p
from pathlib import Path
import json
import os
import re
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from analytics2map.config import RendererConfig, ThemeConfig
from analytics2map.geo_lookup import _normalize
from analytics2map.renderer.map_renderer import MapRenderer, project_point
from analytics2map.schemas import Location, RenderScale
from cartopy.io import shapereader
from shapely.geometry import Point
from shapely.ops import linemerge
from google.analytics.data_v1beta import (
    BetaAnalyticsDataClient, DateRange, Dimension, Filter, FilterExpression,
    Metric, OrderBy, RunReportRequest,
)
from google.oauth2.credentials import Credentials

from map_history import coverage, load_state, publish

SETTINGS = Path(__file__).with_name("settings.json")
SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])
DAY = timedelta(days=1)
SHANGHAI = timezone(timedelta(hours=8))


def report(client, settings, start, end):
    """Request aggregate web views only, never per-event or user dimensions."""
    counts = Counter()
    if start > end:
        return counts
    fields = ["countryId", "city"]
    request = RunReportRequest(
        property="properties/" + settings["property_id"],
        date_ranges=[DateRange(start_date=start.isoformat(), end_date=end.isoformat())],
        dimensions=[Dimension(name=name) for name in fields],
        dimension_filter=FilterExpression(filter=Filter(
            field_name="hostName",
            string_filter=Filter.StringFilter(
                match_type=Filter.StringFilter.MatchType.EXACT, value=settings["hostname"]
            ),
        )),
        metrics=[Metric(name="screenPageViews")],
        order_bys=[OrderBy(dimension=OrderBy.DimensionOrderBy(dimension_name=name))
                   for name in fields],
        limit=50000,
    )
    while True:
        response = client.run_report(request=request)
        if response.metadata.subject_to_thresholding:
            print("::warning::GA4 may omit locations below its reporting threshold.")
        if response.metadata.data_loss_from_other_row or response.metadata.sampling_metadatas:
            raise RuntimeError("Incomplete GA4 report. Keeping the previous archive.")
        for row in response.rows:
            country, city = [v.value.strip() for v in row.dimension_values]
            if not re.fullmatch("[A-Z]{2}", country) or country == "ZZ":
                country = "??"
            if city.lower() in {"(not set)", "(other)", "unknown", "unspecified", "-"}:
                city = ""
            pv = int(row.metric_values[0].value)
            if pv > 0:
                counts[country + "|" + city] += pv
        request.offset += len(response.rows)
        if request.offset >= response.row_count:
            return counts
        if not response.rows:
            raise RuntimeError("Incomplete GA4 pagination. Archive not changed.")


def update(settings, previous, today, fetch):
    """Archive totals and refresh the last four days to absorb reporting delays."""
    start = date.fromisoformat(settings["start_date"])
    source = {k: settings[k] for k in ("property_id", "hostname", "start_date")}
    if previous is None:
        previous = dict(source=source, through=(start - DAY).isoformat(), archived={}, totals={})
    if previous["source"] != source:
        raise ValueError("Source changed. Do not combine different GA4 properties or date ranges.")
    cursor = date.fromisoformat(previous["through"]) + DAY
    cutoff = max(start - DAY, today - 4 * DAY)
    if cursor < start or cursor > cutoff + DAY:
        raise ValueError("Invalid archive date. Check the clock and archive.")
    archive = Counter(previous["archived"])
    if cursor <= cutoff:
        archive.update(fetch(cursor, cutoff))
    current = archive + fetch(cutoff + DAY, today)
    # Keep the reporting window replaceable. Never add a previous display total
    # to a new report, even if a city disappears during GA4 reprocessing.
    displayed = Counter(previous.get("display_totals", previous["totals"])) | current
    if sum(current.values()) < sum(previous["totals"].values()):
        raise ValueError("Cumulative views decreased. Inspect GA4 before replacing the map.")
    if Counter(previous["totals"]) - current:
        print("::warning::GA4 revised city counts. Retaining historical marker sizes.")
    return dict(source=source, through=cutoff.isoformat(), archived=dict(archive),
                totals=dict(current), display_totals=dict(displayed))


def segment(points, closed=False):
    """Encode projected coordinates in hundredths of an SVG unit (0.0025 degrees)."""
    coords = iter(points)
    x, y = (round(n * 100) for n in next(coords))
    parts = [f"M{x} {y}l"]
    for px, py in coords:
        nx, ny = round(px * 100), round(py * 100)
        if (nx, ny) != (x, y):
            parts.append(f"{nx-x} {ny-y}")
            x, y = nx, ny
    if len(parts) < 2:
        return ""
    return " ".join(parts) + ("z" if closed else "")


def country_borders():
    """Derive shared land borders from Natural Earth's China POV country polygons."""
    path = shapereader.natural_earth("10m", "cultural", "admin_0_countries_chn")
    owners, shared = {}, []
    china = None
    for record in shapereader.Reader(path).records():
        attrs = record.attributes
        owner = "CHN" if attrs["SOVEREIGNT"] == "China" else attrs["ADM0_A3"]
        geom = record.geometry
        if attrs["ADM0_A3"] == "CHN":
            china = geom
        for poly in getattr(geom, "geoms", [geom]):
            for ring in (poly.exterior, *poly.interiors):
                for a, b in pairwise(ring.coords):
                    edge = (a, b) if a < b else (b, a)
                    if owners.setdefault(edge, owner) != owner:
                        shared.append(edge)
    if not shared or china is None:
        raise ValueError("Missing country boundaries. Keeping the previous map.")
    return linemerge(shared).geoms, china


def basemap(root, scale, offset):
    """Share the same projected land and border paths between the image and zoom view."""
    land = []
    for group in root.findall(SVG + "g"):
        for polygon in group.iter(SVG + "polygon"):
            values = map(float, polygon.get("points").replace(",", " ").split())
            land.append(segment(zip(values, values), closed=True))
        root.remove(group)
    if not land:
        raise ValueError("Map background is missing.")
    boundaries, china = country_borders()
    borders = [segment(project_point(lat, lon, scale, offset)
                       for lon, lat in line.simplify(0.02).coords)
               for line in boundaries]
    layer = ET.Element(SVG + "g", id="geography", transform="scale(.01)")
    layer.set("data-top", str(offset))
    ET.SubElement(layer, SVG + "path", id="land", fill="#cde7c2", d="".join(land))
    ET.SubElement(layer, SVG + "path", {
        "id": "borders", "fill": "none", "stroke": "#71837c", "stroke-opacity": "0.85",
        "stroke-width": "0.8", "vector-effect": "non-scaling-stroke", "d": "".join(borders),
    })
    root.insert(list(root).index(root.find(SVG + "circle")), layer)
    root.find(SVG + f"rect[@height='{scale.height}']").set("fill", "#96d9eb")
    return china


def representative_city(code, lookup):
    """Prefer the regional capital, then the largest city with known coordinates."""
    info = lookup.gc.get_countries().get(code)
    if not info:
        return None
    capital = info.get("capital")
    if capital and lookup.lookup(capital, code):
        return capital
    candidates = (row for row in lookup.gc.get_cities().values()
                  if row["countrycode"] == code and lookup.lookup(row["name"], code))
    largest = max(candidates, key=lambda row: (row["population"], row["name"]), default=None)
    return largest["name"] if largest else None


def marker_weights(totals, flags, historical, lookup, now):
    """Add one permanent display unit per eligible region after a fresh GA4 query."""
    represented = flags["representatives"]
    locations = (key.split("|", 1) for key in totals.keys() | historical.keys())
    named = {code for code, city in locations if city.strip()}
    for code, stamp in flags["first_seen"].items():
        if code in named or code in represented:
            continue
        if now - datetime.fromisoformat(stamp) < timedelta(hours=48):
            continue
        city = representative_city(code, lookup)
        if city:
            represented[code] = city

    display = Counter(totals)
    for key, weight in historical.items():
        code, city = key.split("|", 1)
        if (code not in flags["countries"] or type(weight) is not int or weight < 1
                or not lookup.lookup(city, code)):
            raise ValueError(f"Invalid historical city or weight: {key}")
        display[key] += weight
    for code, city in represented.items():
        display[f"{code}|{city}"] += 1
    return display


def city_points(display, lookup, country_names):
    """Combine aliases before computing a single marker radius for each city."""
    aliases = {
        ("US", "New York"): "New York City",
        ("DE", "München"): "Munich",
        ("TW", "Taipei City"): "Taipei",
        ("TW", "New Taipei"): "New Taipei City",
    }
    points = {}
    for key, count in sorted(display.items()):
        code, city = key.split("|", 1)
        if not city or code not in country_names:
            continue
        city = aliases.get((code, city), city)
        if code == "TW" and not lookup.lookup(city, code):
            city = city.removesuffix(" City") if city.endswith(" City") else city + " City"
        if not lookup.lookup(city, code):
            continue
        location = Location(city=city, country=code)
        name = (code, _normalize(city))
        points[name] = (location, count + points.get(name, (None, 0))[1])
    return points


def render(totals, output, flags, historical_weights, now):
    scale = RenderScale(slug="world", width=1440, height=720, land_resolution="10m",
                        simplify_tolerance=0.0125)
    theme = ThemeConfig(background_color="#ffffff", land_fill="#d8dfe6",
                        land_stroke="#d8dfe6", grid_stroke="none",
                        bubble_fill="#164e86", bubble_stroke="#ffffff", bubble_opacity=0.84)
    renderer = MapRenderer(RendererConfig(output_dir=output, scales=[scale], theme=theme))
    # ISO country IDs avoid name/FIPS collisions. Unknown GA4 cities get no fallback.
    lookup = renderer.lookup
    lookup._country_centroids.clear()
    country_names = {code: info["name"] for code, info in lookup.gc.get_countries().items()}
    lookup._country_index.update({code.lower(): code for code in country_names})
    # Display names only. Keep ISO codes for coordinates, merging and coverage.
    country_names.update({"US": "USA", "GB": "UK", "HK": "China", "MO": "China", "TW": "China"})
    display = marker_weights(totals, flags, historical_weights, lookup, now)
    points = city_points(display, lookup, country_names)
    if not points:
        return False
    renderer.render(points)
    svg = output / "visitors-world.svg"
    doc = ET.parse(svg)
    root = doc.getroot()
    offset = scale.title_font_size + 40
    china = basemap(root, scale, offset)
    # The pinned renderer emits one circle per prevalidated point, in insertion order.
    # Fail on a count mismatch instead of publishing incorrect labels.
    for dot, (location, count) in zip(root.iter(SVG + "circle"), points.values(), strict=True):
        # Keep the projected center. A fixed scale prevents changes in one city resizing others.
        weight = log1p(count)
        dot.set("r", f"{3 + 5 * weight / (4 + weight):.3f}")
        dot.set("stroke-width", "0.7")
        city = location.city
        if location.country == "US" and city == "New York City":
            city = "New York"
        country = country_names[location.country]
        # The source codes used for geocoding may differ from the map's POV.
        if location.country == "IN":
            lat, lon = lookup.lookup(city, location.country)
            if china.covers(Point(lon, lat)):
                country = "China"
        label = country if city.casefold() == country.casefold() else f"{city}, {country}"
        ET.SubElement(dot, SVG + "title").text = label
    # Replace the upstream event-count banner with geographic coverage only.
    root.remove(root.find(SVG + "text"))
    root.remove(root.find(SVG + "rect[@rx]"))
    draw_summary(root, offset, len(points), len(flags["countries"]))
    doc.write(output / "world.svg", encoding="utf-8", xml_declaration=True)
    svg.unlink()
    return True


def draw_summary(root, offset, cities, regions):
    """Include the same two counts in the static fallback and interactive map."""
    metrics = [(cities, "Mapped cities"), (regions, "Countries / regions")]
    height = 870
    root.attrib.update(viewBox=f"0 {offset - 150} 1440 {height}", width="1440", height=str(height))
    root.insert(0, ET.Element(SVG + "rect", x="0", y=str(offset - 150), width="1440",
                              height="150", fill="#fff"))
    ET.SubElement(root, SVG + "title").text = ", ".join(
        f"{value:,} {label}" for value, label in metrics)
    bar = ET.SubElement(root, SVG + "g", id="statistics")
    bar.set("font-family", "Arial, sans-serif")
    for i, (value, label) in enumerate(metrics):
        x = 470 + 500 * i
        if i:
            ET.SubElement(bar, SVG + "line", x1="720", x2="720",
                          y1=str(offset-123), y2=str(offset-43), stroke="#d8e1e9",
                          **{"stroke-width": "2"})
        for kind, y, size, weight, color, text in (
            ("value", offset - 80, 52, "600", "#183f66", f"{value:,}"),
            ("caption", offset - 32, 31, "400", "#475b6c", label),
        ):
            ET.SubElement(bar, SVG + "text", {
                "class": kind, "x": str(x), "y": str(y), "font-size": str(size),
                "font-weight": weight, "text-anchor": "middle", "fill": color,
            }).text = text


def main(output):
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    previous = load_state(settings, output)
    client = BetaAnalyticsDataClient(credentials=Credentials(os.environ["GA_TOKEN"]))
    now = datetime.now(SHANGHAI)
    today = now.date()
    state = update(settings, previous, today,
                   lambda start, end: report(client, settings, start, end))
    state["flag_counter"] = previous["flag_counter"]
    flags = state["flag_counter"] = coverage(settings, state, output, now)
    with TemporaryDirectory() as folder:
        temp = Path(folder)
        if not render(state["display_totals"], temp, flags,
                      settings["flag_counter"].get("historical_city_weights", {}), now):
            raise RuntimeError("No mapped cities. Keeping the previous map.")
        publish(output, settings, state, (temp / "world.svg").read_bytes(), today)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
