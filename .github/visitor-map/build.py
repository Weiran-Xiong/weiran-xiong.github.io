"""Merge GA4 city totals into an archive and draw the public analytics2map SVG."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

from analytics2map.config import RendererConfig, ThemeConfig
from analytics2map.geo_lookup import _normalize
from analytics2map.renderer.map_renderer import MapRenderer
from analytics2map.schemas import Location, RenderScale
from google.analytics.data_v1beta import (
    BetaAnalyticsDataClient, DateRange, Dimension, Filter, FilterExpression,
    Metric, OrderBy, RunReportRequest,
)
from google.oauth2.credentials import Credentials

SETTINGS = Path(__file__).with_name("settings.json")
SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])
DAY = timedelta(days=1)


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
    """Freeze older totals, refreshing four recent days to absorb reporting lag."""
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
    if sum(current.values()) < sum(previous["totals"].values()):
        raise ValueError("Cumulative views decreased. Inspect GA4 before replacing the map.")
    return dict(source=source, through=cutoff.isoformat(), archived=dict(archive),
                totals=dict(current))


def render(totals, output):
    scale = RenderScale(slug="world", width=1440, height=720, dot_min_radius=3.6,
                        dot_max_radius=13, land_resolution="110m", simplify_tolerance=0.25)
    theme = ThemeConfig(background_color="#ffffff", land_fill="#d8dfe6",
                        land_stroke="#d8dfe6", grid_stroke="none",
                        bubble_fill="#164e86", bubble_stroke="#ffffff", bubble_opacity=0.84)
    renderer = MapRenderer(RendererConfig(output_dir=output, scales=[scale], theme=theme))
    # ISO country IDs avoid name/FIPS collisions. Never substitute a capital for an unknown city.
    lookup = renderer.lookup
    lookup._country_centroids.clear()
    lookup._country_index.update({code.lower(): code for code in lookup.gc.get_countries()})
    aliases = {("US", "New York"): "New York City"}
    points, countries = {}, set()
    for key, count in sorted(totals.items()):
        code, city = key.split("|", 1)
        if code not in lookup.gc.get_countries():
            continue
        countries.add(code)
        city = aliases.get((code, city), city)
        if not city or not lookup.lookup(city, code):
            continue
        location = Location(city=city, country=code)
        name = (code, _normalize(city))
        points[name] = (location, count + points.get(name, (None, 0))[1])
    if not points:
        return False
    renderer.render(points)
    svg = output / "visitors-world.svg"
    doc = ET.parse(svg)
    root = doc.getroot()
    # The pinned renderer emits one circle per prevalidated point, in insertion order.
    # Fail on a count mismatch instead of publishing incorrect labels.
    for dot, (location, _) in zip(root.iter(SVG + "circle"), points.values(), strict=True):
        ET.SubElement(dot, SVG + "title").text = location.city
    # Replace the upstream event-count banner with geographic coverage only.
    root.remove(root.find(SVG + "text"))
    root.remove(root.find(SVG + "rect[@rx]"))
    for group in root.findall(SVG + "g"):
        if group.get("stroke") == "none":
            root.remove(group)
    for polygon in root.iter(SVG + "polygon"):
        polygon.set("points", " ".join(f"{float(n):.1f}" for n in
                    polygon.get("points").replace(",", " ").split()))
    # Keep mobile labels readable when the SVG is used as a fluid image.
    offset = scale.title_font_size + 40
    root.attrib.update(viewBox=f"0 {offset - 150} 1440 870", width="1440", height="870")
    banner = ET.Element(SVG + "rect", x="0", y=str(offset - 150), width="1440",
                        height="151", fill="#ffffff")
    root.insert(0, banner)
    ET.SubElement(root, SVG + "style").text = (
        "@media(max-width:540px){.value{font-size:68px}.caption{font-size:45px}}"
    )
    metrics = [(len(points), "Mapped cities"),
               (len(countries), "Countries / regions")]
    ET.SubElement(root, SVG + "title").text = ", ".join(
        f"{value:,} {label}" for value, label in metrics)
    for x, (value, label) in zip((450, 990), metrics):
        for y, size, weight, fill, text in (
            (offset - 78, 53, "600", "#183f66", f"{value:,}"),
            (offset - 22, 33, "400", "#475b6c", label)
        ):
            ET.SubElement(root, SVG + "text", {
                "class": "caption" if text == label else "value",
                "x": str(x), "y": str(y), "font-size": str(size), "font-weight": weight,
                "text-anchor": "middle", "font-family": "Arial, sans-serif", "fill": fill,
            }).text = text
    doc.write(output / "world.svg", encoding="utf-8", xml_declaration=True)
    svg.unlink()
    return True


def main(output):
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    path = output / "cities.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if not previous and (output / "world.svg").exists():
        raise RuntimeError("Missing archive. Recover cities.json from branch history.")
    client = BetaAnalyticsDataClient(credentials=Credentials(os.environ["GA_TOKEN"]))
    today = datetime.now(timezone(timedelta(hours=8))).date()
    state = update(settings, previous, today,
                   lambda start, end: report(client, settings, start, end))
    if not state["totals"]:
        print("No reported page views yet. The existing footer remains visible.")
        return
    if not render(state["totals"], output) and (output / "world.svg").exists():
        raise RuntimeError("No mapped cities. Keeping the previous map.")
    path.write_text(json.dumps(state, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
