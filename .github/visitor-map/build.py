"""Merge GA4 city totals into an archive and draw the public analytics2map SVG."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException, HTTPSConnection
from itertools import pairwise
from math import log1p
from pathlib import Path
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

from analytics2map.config import RendererConfig, ThemeConfig
from analytics2map.geo_lookup import _normalize
from analytics2map.renderer.map_renderer import MapRenderer, project_point
from analytics2map.schemas import Location, RenderScale
from cartopy.io import shapereader
from geonamescache import GeonamesCache
from shapely.geometry import Point
from shapely.ops import linemerge
from google.analytics.data_v1beta import (
    BetaAnalyticsDataClient, DateRange, Dimension, Filter, FilterExpression,
    Metric, OrderBy, RunReportRequest,
)
from google.oauth2.credentials import Credentials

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
    """Freeze completed months once the last four reporting days have settled."""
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
    # Keep one month boundary in the existing aggregate archive. Never rewind
    # a legacy checkpoint already in this month or publish visit dates.
    first = today.replace(day=1)
    cutoff = max(cursor - DAY, min(cutoff, first - DAY))
    archive = Counter(previous["archived"])
    if cursor <= cutoff:
        archive.update(fetch(cursor, cutoff))
    if cutoff >= first:
        # Only during migration from the previous rolling four-day archive.
        prior = fetch(start, first - DAY) if start < first else Counter()
        current = archive + fetch(cursor, today)
    else:
        prior = archive.copy()
        if cutoff + DAY < first:
            prior.update(fetch(cutoff + DAY, first - DAY))
        current = prior + fetch(max(start, first), today)
    if sum(current.values()) < sum(previous["totals"].values()):
        raise ValueError("Cumulative views decreased. Inspect GA4 before replacing the map.")
    state = dict(source=source, through=cutoff.isoformat(), archived=dict(archive),
                 totals=dict(current))
    # Only cumulative counts are persisted. The pre-month set stays in memory.
    return state, set(prior)


def flag_coverage(counter, previous):
    """Accumulate country codes separately from GA4 page views and city markers."""
    counter_id = counter["id"]
    codes = set(counter["countries"])
    if previous.get("id") == counter_id:
        codes.update(previous["countries"])

    # Request only the public country summary. Never load the counting image.
    # Do not follow redirects, or allow an unavailable summary to block GA4.
    connection = HTTPSConnection("s01.flagcounter.com", timeout=8)
    try:
        connection.request("GET", f"/countries/{counter_id}/")
        response = connection.getresponse()
        if response.status != 200:
            raise OSError(f"HTTP {response.status}")
        html = response.read(1_000_000).decode("utf-8", errors="replace")
        # Each flag row links to a country chart for this specific counter.
        pattern = rf"""href=["']?/detail30/([a-z]{{2}})/{re.escape(counter_id)}(?=["'\s>/])"""
        found = {code.upper() for code in re.findall(pattern, html)}
        if not found:
            raise OSError("no country rows found")
        codes.update(found)
    except (HTTPException, OSError) as error:
        print(f"::warning::Flag Counter unavailable ({error}). Keeping saved countries.")
    finally:
        connection.close()
    valid = codes.intersection(GeonamesCache().get_countries())
    return {"id": counter_id, "countries": sorted(valid)}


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
    ET.SubElement(layer, SVG + "path", id="land", fill="#dce3ea", d="".join(land))
    ET.SubElement(layer, SVG + "path", {
        "id": "borders", "fill": "none", "stroke": "#ffffff", "stroke-opacity": "0.86",
        "stroke-width": "0.8", "vector-effect": "non-scaling-stroke", "d": "".join(borders),
    })
    root.insert(list(root).index(root.find(SVG + "circle")), layer)
    return china


def render(totals, output, flag_countries, historical_weights, *, prior, today):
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
    aliases = {("US", "New York"): "New York City", ("DE", "München"): "Munich"}
    points, countries = {}, set(flag_countries)
    seen, earlier = set(), set()
    # Fixed display weights are never written back to the GA4 archive.
    display = Counter(totals)
    for key, weight in (historical_weights or {}).items():
        code, city = key.split("|", 1)
        if (code not in countries or type(weight) is not int or weight < 1
                or not lookup.lookup(city, code)):
            raise ValueError(f"Invalid historical city or weight: {key}")
        display[key] += weight
    for key, count in sorted(display.items()):
        code, city = key.split("|", 1)
        if code not in country_names:
            continue
        countries.add(code)
        city = aliases.get((code, city), city)
        if not city or not lookup.lookup(city, code):
            continue
        location = Location(city=city, country=code)
        name = (code, _normalize(city))
        if key in totals:
            seen.add(name)
        if key in prior:
            earlier.add(name)
        points[name] = (location, count + points.get(name, (None, 0))[1])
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
    new_cities = len(seen - earlier)
    metrics = [(len(points), "Mapped cities"),
               (len(countries), "Countries / regions"),
               (new_cities, "New cities this month")]
    draw_summary(root, offset, metrics, today, bool(historical_weights))
    doc.write(output / "world.svg", encoding="utf-8", xml_declaration=True)
    svg.unlink()
    return True


def draw_summary(root, offset, metrics, today, estimates):
    """Keep a readable static SVG fallback as well as machine-readable map statistics."""
    height = 938
    root.attrib.update(viewBox=f"0 {offset - 150} 1440 {height}", width="1440", height=str(height))
    root.insert(0, ET.Element(SVG + "rect", x="0", y=str(offset - 150), width="1440",
                              height="150", fill="#fff"))
    stamp = f"Last updated: {today:%b} {today.day}, {today.year}"
    ET.SubElement(root, SVG + "title").text = ", ".join(
        f"{value:,} {label}" for value, label in metrics)
    bar = ET.SubElement(root, SVG + "g", id="statistics")
    bar.set("data-updated", today.isoformat())
    bar.set("font-family", "Arial, sans-serif")
    for i, (value, label) in enumerate(metrics):
        x = 240 + 480 * i
        if i:
            ET.SubElement(bar, SVG + "line", x1=str(x-240), x2=str(x-240),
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
    if estimates:
        ET.SubElement(bar, SVG + "text", {
            "class": "note", "x": "0", "y": str(offset + 765), "font-size": "24", "fill": "#566a7a",
        }).text = "Some past visits are shown at representative cities."
    ET.SubElement(bar, SVG + "text", {
        "class": "updated", "x": "1440", "y": str(offset + 765),
        "text-anchor": "end", "font-size": "24", "fill": "#566a7a",
    }).text = stamp


def main(output):
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    path = output / "cities.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if not previous and (output / "world.svg").exists():
        raise RuntimeError("Missing archive. Recover cities.json from branch history.")
    client = BetaAnalyticsDataClient(credentials=Credentials(os.environ["GA_TOKEN"]))
    today = datetime.now(SHANGHAI).date()
    state, prior = update(settings, previous, today,
                          lambda start, end: report(client, settings, start, end))
    if not state["totals"]:
        print("No reported page views yet. The existing footer remains visible.")
        return
    flags = flag_coverage(settings["flag_counter"], (previous or {}).get("flag_counter", {}))
    state["flag_counter"] = flags
    rendered = render(state["totals"], output, flags["countries"],
                      settings["flag_counter"].get("historical_city_weights"),
                      prior=prior, today=today)
    if not rendered and (output / "world.svg").exists():
        raise RuntimeError("No mapped cities. Keeping the previous map.")
    path.write_text(json.dumps(state, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
