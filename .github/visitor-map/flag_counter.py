"""Archive public Flag Counter totals without requesting the counting image."""

from datetime import date, datetime, timedelta, timezone
from html import unescape
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
import json
import re
import sys
import time

from restore import render

HERE = Path(__file__).parent
SHANGHAI = timezone(timedelta(hours=8))
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"


def fetch(path):
    connection = HTTPSConnection("s01.flagcounter.com", timeout=12)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            raise OSError(f"Flag Counter returned HTTP {response.status}")
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("Unexpectedly large statistics page")
        return data.decode("utf-8", errors="replace")
    finally:
        connection.close()


def plain(html):
    return unescape(re.sub(r"<[^>]*>", " ", html)).strip()


def country_counts(counter, read):
    """Check consecutive page ranges and collect only country-level chart rows."""
    chart = re.compile(r"""href=["']?/detail30/([a-zA-Z]{2})/""" + re.escape(counter)
                       + r"""(?=["'\s>/])""")
    countries = {}
    total = None
    for page in range(1, 256):
        suffix = "" if page == 1 else str(page)
        html = read(f"/countries/{counter}/{suffix}")
        span = re.search(r"Countries\s+(\d+)\s*-\s*(\d+)\s+of\s+(\d+)", plain(html))
        if not span:
            raise ValueError("Missing country range")
        first, last, size = map(int, span.groups())
        if not (first == len(countries) + 1 <= last <= size <= 255) or total not in (None, size):
            raise ValueError("Inconsistent country pagination")
        total = size
        for row in re.split(r"<tr\b", html, flags=re.I):
            cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)
            for index, cell in enumerate(cells):
                match = chart.search(cell)
                if not match:
                    continue
                code = match[1].upper()
                value = plain(cells[index - 1]) if index else ""
                if code in countries or not re.fullmatch(NUMBER, value):
                    raise ValueError("Duplicate or invalid country row")
                countries[code] = int(value.replace(",", ""))
        if len(countries) != last:
            raise ValueError("Incomplete country page")
        if last == total:
            return countries
    raise ValueError("Too many country pages")


def collect(counter, today, read=fetch):
    countries = country_counts(counter, read)
    html = read(f"/more30/{counter}/")
    if not re.search(r"""href=["']?/countries/""" + re.escape(counter) + r"""/(?=["'\s>])""", html):
        raise ValueError("Unexpected counter on the lifetime report")
    summary = plain(html)
    match = re.search(rf"This counter has been viewed\s+({NUMBER})\s+times?\s+by\s+"
                      rf"({NUMBER})\s+visitors?\b", summary, re.I)
    if not match:
        raise ValueError("Missing lifetime totals")
    views, visitors = (int(n.replace(",", "")) for n in match.groups())
    return dict(id=counter, as_of=today.isoformat(), visitors=visitors,
                pageviews=views, countries=countries)


def validate(snapshot, counter):
    if snapshot["id"] != counter:
        raise ValueError("Counter ID changed")
    if date.fromisoformat(snapshot["as_of"]).isoformat() != snapshot["as_of"]:
        raise ValueError("Invalid snapshot date")
    counts = snapshot["countries"]
    if not isinstance(counts, dict) or not 1 <= len(counts) <= 255:
        raise ValueError("Invalid country list")
    if any(not re.fullmatch("[A-Z]{2}", code) or type(n) is not int or n < 1
           for code, n in counts.items()):
        raise ValueError("Invalid country total")
    if (type(snapshot["visitors"]) is not int or type(snapshot["pageviews"]) is not int
            or sum(counts.values()) != snapshot["visitors"]
            or snapshot["visitors"] > snapshot["pageviews"]):
        raise ValueError("Lifetime and country totals disagree")


def check_progress(current, previous):
    if (current["as_of"] < previous["as_of"]
            or current["visitors"] < previous["visitors"]
            or current["pageviews"] < previous["pageviews"]
            or any(current["countries"].get(code, 0) < n
                   for code, n in previous["countries"].items())):
        raise ValueError("Flag Counter counts or date went backwards. Check for a reset.")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def archive(output, snapshot, baseline):
    """Verify against the baseline and both copies of the last successful backup."""
    counter = baseline["id"]
    validate(baseline, counter)
    validate(snapshot, counter)
    check_progress(snapshot, baseline)
    latest = output / "flag-counter.json"
    history = output / "flag-counter"
    dated = max(history.glob("????-??-??.json"), default=None)
    if not latest.exists() and not dated and (output / "flag-counter.svg").exists():
        raise ValueError("Restore missing counter totals from branch history")
    for path in (latest, dated):
        if path and path.exists():
            previous = read_json(path)
            validate(previous, counter)
            check_progress(snapshot, previous)

    svg = render(snapshot)
    data = json.dumps(snapshot, indent=2) + "\n"
    history.mkdir(parents=True, exist_ok=True)
    (history / (snapshot["as_of"] + ".json")).write_text(data, encoding="utf-8")
    latest.write_text(data, encoding="utf-8")
    (output / "flag-counter.svg").write_text(svg, encoding="utf-8")


def main(output):
    counter = read_json(HERE / "settings.json")["flag_counter"]["id"]
    baseline = read_json(HERE / "flag-counter-baseline.json")
    if not re.fullmatch("[a-zA-Z0-9]+", counter) or counter != baseline["id"]:
        raise ValueError("Check the configured counter ID and archive baseline")
    # Two requests can straddle a new visit. Retry the whole report together.
    for attempt in range(3):
        try:
            snapshot = collect(counter, datetime.now(SHANGHAI).date())
            validate(snapshot, counter)
            break
        except (OSError, HTTPException, ValueError) as error:
            if attempt == 2:
                raise
            print(f"Retrying Flag Counter after an incomplete report: {error}")
            time.sleep(4 * (attempt + 1))
    archive(output, snapshot, baseline)
    print(f"Archived {snapshot['visitors']} visitors across {len(snapshot['countries'])} "
          f"countries and regions, {snapshot['pageviews']} pageviews.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
