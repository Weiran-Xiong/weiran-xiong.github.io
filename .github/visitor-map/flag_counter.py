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


def lifetime(html, counter):
    """Require the correct counter on every history page, including page two."""
    if not re.search(r"""href=["']?/countries/""" + re.escape(counter) + r"""/(?=["'\s>])""", html):
        raise ValueError("Unexpected counter on the lifetime report")
    text = " ".join(plain(html).split())
    match = re.search(rf"\bThis counter has been viewed ({NUMBER}) times? by "
                      rf"({NUMBER}) visitors?\b", text, re.I)
    if match:
        views, visitors = (int(n.replace(",", "")) for n in match.groups())
        return visitors, views
    return None


def daily_rows(html):
    """Read a contiguous prefix from Today through the older dated rows."""
    rows = []
    found = False
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>", html, re.I | re.S):
        cells = [" ".join(plain(cell).split()) for cell in
                 re.findall(r"<td\b[^>]*>(.*?)</td\s*>", row, re.I | re.S)]
        if not found:
            found = cells == ["Date", "Visitors", "Flag Counter Views"]
            continue
        if len(cells) != 3 or not all(re.fullmatch(NUMBER, n) for n in cells[1:]):
            break
        visitors, views = (int(n.replace(",", "")) for n in cells[1:])
        if visitors > views:
            break
        if not rows:
            if cells[0] != "Today":
                break
            day = None
        else:
            try:
                day = datetime.strptime(cells[0], "%B %d, %Y").date()
            except ValueError:
                break
            if len(rows) == 1:
                # The service's calendar can differ from the archive's time zone.
                rows[0] = (day + timedelta(days=1), *rows[0][1:])
            elif day != rows[-1][0] - timedelta(days=1):
                break
        rows.append((day, visitors, views))
    return rows if len(rows) >= 2 else []


def from_daily_rows(rows, previous):
    """Add changes since a verified partial day, including only the rest of that day."""
    anchor = previous.get("report_day") if previous else None
    if not anchor:
        return None
    start = date.fromisoformat(anchor["date"])
    visitors, views = previous["visitors"], previous["pageviews"]
    for day, added, hits in rows:
        if day == start:
            added -= anchor["visitors"]
            hits -= anchor["pageviews"]
            if added < 0 or hits < added:
                raise ValueError("Daily totals went backwards or disagree")
            return visitors + added, views + hits
        visitors += added
        views += hits
    return None


def collect(counter, today, read, window=30, previous=None):
    # Each history view has the same lifetime header above its daily rows.
    first_page = "" if window == 30 else "1"
    countries = country_counts(counter, read, first_page)
    path = f"/more{window}/{counter}/"
    html = read(path + first_page)
    totals = lifetime(html, counter)
    rows = daily_rows(html)
    if rows and (today - rows[0][0]).days not in (0, 1):
        rows = []
    on_first_page = totals is not None
    if totals is None and re.search(r"""href=["']?""" + re.escape(path) + r"""2(?=["'\s>])""", html):
        try:
            second = read(path + "2")
        except (ValueError, OSError, HTTPException) as error:
            print(f"Second history page unavailable ({type(error).__name__}).")
        else:
            totals = lifetime(second, counter)
            if totals is not None:
                print("Using the lifetime header from the second history page.")
    deltas = None
    if not on_first_page and previous and previous["id"] == counter:
        deltas = from_daily_rows(rows, previous)
        if totals is None and deltas is not None:
            totals = deltas
            print("Reconciled daily changes against the previous Flag Counter snapshot.")
        elif deltas is not None and totals != deltas:
            raise ValueError("Second history page and daily totals disagree")
    if totals is None:
        raise ValueError(f"Missing lifetime totals on more{window} and no complete daily "
                         f"history since the last checkpoint ({len(rows)} usable rows)")
    visitors, views = totals
    snapshot = dict(id=counter, as_of=today.isoformat(), visitors=visitors,
                    pageviews=views, countries=countries)
    # A cached second page may describe a different instant from the first.
    if rows and (on_first_page or deltas is not None):
        day, added, hits = rows[0]
        if 0 <= visitors - added <= views - hits:
            snapshot["report_day"] = dict(date=day.isoformat(), visitors=added, pageviews=hits)
    return snapshot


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
    if "report_day" in snapshot:
        anchor = snapshot["report_day"]
        added, hits = anchor["visitors"], anchor["pageviews"]
        day = date.fromisoformat(anchor["date"])
        if (day.isoformat() != anchor["date"]
                or (date.fromisoformat(snapshot["as_of"]) - day).days not in (0, 1)
                or type(added) is not int or type(hits) is not int or not 0 <= added <= hits
                or not 0 <= visitors - added <= views - hits):
            raise ValueError("Invalid daily checkpoint")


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


def verified_report(config, previous=None, anchor=None):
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
            snapshot = collect(counter, datetime.now(SHANGHAI).date(), read, window,
                               previous=anchor or previous)
            validate(snapshot, counter)
            if previous:
                check_progress(snapshot, previous)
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
    latest = output / "flag-counter.json"
    if not latest.exists():
        latest = max((output / "flag-counter").glob("????-??-??.json"), default=None)
    if latest is None:
        raise ValueError("Restore the missing counter archive from branch history")
    previous = generations(read_json(latest)).get(config["id"])
    anchor = previous
    if previous and "report_day" not in previous:
        # Existing archives predate the daily fields. Use the verified original
        # counter checkpoint only while its report date is still on the live page.
        seed = read_json(HERE / "flag-counter-recovery.json")
        if seed["id"] == config["id"] and seed["as_of"] <= previous["as_of"]:
            validate(seed, config["id"])
            check_progress(previous, seed)
            anchor = seed
    snapshot = archive(output, verified_report(config, previous, anchor), baseline, config["id"])
    print(f"Archived {snapshot['visitors']} visitors across {len(snapshot['countries'])} "
          f"countries and regions, {snapshot['pageviews']} pageviews.")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), recovery_only=sys.argv[2:] == ["--recover-only"])
    except ValueError as error:
        message = str(error).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error::Flag Counter backup failed: {message}", flush=True)
        sys.exit(1)
