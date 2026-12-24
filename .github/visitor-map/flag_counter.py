"""Archive public Flag Counter totals without requesting the counting image."""

from collections import Counter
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


def active_counter():
    config = read_json(HERE.parents[1] / "_data/flag_counter.json")
    if (not re.fullmatch(r"[a-zA-Z0-9]{1,32}", config["id"])
            or not re.fullmatch(r"s[0-9]{1,3}", config["server"])
            or config["first_id"] != read_json(HERE / "flag-counter-baseline.json")["id"]):
        raise ValueError("Check the active Flag Counter ID, server and original ID")
    return config


def fetch(path, server):
    connection = HTTPSConnection(f"{server}.flagcounter.com", timeout=12)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"{path} returned HTTP {response.status}")
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("Unexpectedly large statistics page")
        return data.decode("utf-8", errors="replace")
    finally:
        connection.close()


def plain(html):
    return unescape(re.sub(r"<[^>]*>", " ", html)).strip()


def country_counts(counter, read, first_page=""):
    """Check consecutive page ranges and collect only country-level chart rows."""
    chart = re.compile(r"""href=["']?/detail30/([a-zA-Z]{2})/""" + re.escape(counter)
                       + r"""(?=["'\s>/])""")
    countries = {}
    total = None
    for page in range(1, 256):
        suffix = first_page if page == 1 else str(page)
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


def collect(counter, today, read, window=30):
    # Each history view has the same lifetime header above its daily rows.
    first_page = "" if window == 30 else "1"
    countries = country_counts(counter, read, first_page)
    html = read(f"/more{window}/{counter}/{first_page}")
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
    visitors, views = snapshot["visitors"], snapshot["pageviews"]
    if type(visitors) is not int or type(views) is not int:
        raise ValueError("Invalid lifetime totals")
    if sum(counts.values()) != visitors or visitors > views:
        raise ValueError(f"Totals disagree (country sum {sum(counts.values())}, "
                         f"visitors {visitors}, pageviews {views})")


def check_progress(current, previous):
    if (current["as_of"] < previous["as_of"]
            or current["visitors"] < previous["visitors"]
            or current["pageviews"] < previous["pageviews"]
            or any(current["countries"].get(code, 0) < n
                   for code, n in previous["countries"].items())):
        raise ValueError("Flag Counter counts or date went backwards. Check for a reset.")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def combine(records, active):
    """Sum one cumulative snapshot per counter, never daily snapshots."""
    if len(records) == 1:
        return records[active]
    countries = Counter()
    for record in records.values():
        countries.update(record["countries"])
    return dict(id=active, as_of=records[active]["as_of"],
                visitors=sum(countries.values()),
                pageviews=sum(item["pageviews"] for item in records.values()),
                countries=dict(countries), generations=list(records.values()))


def generations(saved):
    """Accept the original single-counter format and verify multi-counter totals."""
    validate(saved, saved["id"])
    rows = saved.get("generations", [saved])
    records = {}
    for row in rows:
        key = row["id"]
        if (not re.fullmatch(r"[a-zA-Z0-9]{1,32}", key) or key in records
                or "generations" in row or row["as_of"] > saved["as_of"]):
            raise ValueError("Invalid counter history")
        validate(row, key)
        records[key] = row
    if saved["id"] not in records or combine(records, saved["id"]) != saved:
        raise ValueError("Counter totals do not match their history")
    return records


def archive(output, snapshot, baseline, active=None):
    """Freeze inactive counters and replace only the configured counter's totals."""
    active = active or baseline["id"]
    validate(snapshot, active)
    latest = output / "flag-counter.json"
    history = output / "flag-counter"
    dated = max(history.glob("????-??-??.json"), default=None)
    if not latest.exists() and not dated and (output / "flag-counter.svg").exists():
        raise ValueError("Restore missing counter totals from branch history")

    records = generations(baseline)
    for path in (dated, latest):
        if path and path.exists():
            previous = read_json(path)
            prior = generations(previous)
            if not records.keys() <= prior.keys():
                raise ValueError("Missing historical counter. Inspect the archive.")
            for key, row in records.items():
                check_progress(prior[key], row)
            if snapshot["as_of"] < previous["as_of"]:
                raise ValueError("A newer backup already exists")
            records = prior
    if active in records:
        check_progress(snapshot, records[active])
    records[active] = snapshot
    combined = combine(records, active)
    generations(combined)
    svg = render(combined)
    data = json.dumps(combined, indent=2) + "\n"
    history.mkdir(parents=True, exist_ok=True)
    (history / (combined["as_of"] + ".json")).write_text(data, encoding="utf-8")
    latest.write_text(data, encoding="utf-8")
    (output / "flag-counter.svg").write_text(svg, encoding="utf-8")
    return combined


def verified_report(config):
    """Read both pages afresh on each attempt, including after a partial response."""
    counter = config["id"]
    attempts = [(0, 30), (5, 7), (20, 90), (60, 30)]

    def read(path):
        try:
            return fetch(path, config["server"])
        except (OSError, HTTPException) as error:
            raise ValueError(f"{path} failed ({type(error).__name__})") from error

    for attempt, (wait, window) in enumerate(attempts, 1):
        if wait:
            time.sleep(wait)
        try:
            snapshot = collect(counter, datetime.now(SHANGHAI).date(), read, window)
            validate(snapshot, counter)
            return snapshot
        except ValueError as error:
            print(f"Flag Counter attempt {attempt}/{len(attempts)} (more{window}): {error}",
                  flush=True)
            if attempt == len(attempts):
                raise


def recover(output, baseline, checkpoint):
    """Fill a gap only while both published copies predate the verified snapshot."""
    validate(checkpoint, baseline["id"])
    latest = output / "flag-counter.json"
    dated = max((output / "flag-counter").glob("????-??-??.json"), default=None)
    if not latest.exists() and not dated:
        raise ValueError("Restore the missing counter archive from branch history")
    for path in (latest, dated):
        if path and path.exists():
            saved = read_json(path)
            if saved["as_of"] >= checkpoint["as_of"] or saved["id"] != checkpoint["id"]:
                return
    archive(output, checkpoint, baseline)
    print(f"Restored the verified counter snapshot for {checkpoint['as_of']}.")


def main(output, recovery_only=False):
    config = active_counter()
    baseline = read_json(HERE / "flag-counter-baseline.json")
    if recovery_only:
        recover(output, baseline, read_json(HERE / "flag-counter-recovery.json"))
        return
    if not (output / "flag-counter.json").exists() and not any(
            (output / "flag-counter").glob("????-??-??.json")):
        raise ValueError("Restore the missing counter archive from branch history")
    snapshot = archive(output, verified_report(config), baseline, config["id"])
    print(f"Archived {snapshot['visitors']} visitors across {len(snapshot['countries'])} "
          f"countries and regions, {snapshot['pageviews']} pageviews.")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), recovery_only=sys.argv[2:] == ["--recover-only"])
    except ValueError as error:
        message = str(error).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error::Flag Counter backup failed: {message}", flush=True)
        sys.exit(1)
