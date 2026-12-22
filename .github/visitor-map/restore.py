"""Draw a standalone, read-only SVG from an archived visitor summary."""

from datetime import date
import re


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError("Expected a nonnegative integer count")
    return f"{value:,}"


def render(snapshot):
    """Render up to 255 country totals without external images or emoji fonts."""
    countries = snapshot["countries"]
    if not isinstance(countries, dict) or not 1 <= len(countries) <= 255:
        raise ValueError("Expected 1 to 255 countries")
    stamp = date.fromisoformat(snapshot["as_of"]).isoformat()
    visitors = _count(snapshot["visitors"])
    pageviews = _count(snapshot["pageviews"])
    for code, count in countries.items():
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z]{2}", code):
            raise ValueError("Expected a two-letter country code")
        _count(count)

    heading = "All-time visitors" if snapshot.get("generations") else "Visitors"
    columns = 8
    rows = (len(countries) + columns - 1) // columns
    height = 68 + 28 * rows
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="960" height="{height}" '
        f'viewBox="0 0 960 {height}" font-family="Arial, sans-serif" fill="#161616">',
        f'<title>Archived {stamp} — {visitors} visitors, {pageviews} pageviews</title>',
        f'<rect x=".5" y=".5" width="959" height="{height - 1}" rx="4" '
        'fill="white" stroke="#c8c8c8"/>',
        f'<text x="12" y="25" font-size="21" font-weight="bold">{heading}: {visitors}</text>',
        f'<text x="948" y="24" font-size="15" text-anchor="end" fill="#516579">'
        f'Archived {stamp}</text>',
    ]
    for index, code in enumerate(sorted(countries, key=countries.get, reverse=True)):
        row, col = divmod(index, columns)
        total = _count(countries[code])
        # Keep long counts within their column without rounding them.
        fit = ' textLength="72" lengthAdjust="spacingAndGlyphs"' if len(total) > 8 else ""
        svg.extend([
            f'<g transform="translate({12 + col * 117} {36 + row * 28})">',
            '<rect width="32" height="21" rx="3" fill="#e7f0fa"/>',
            f'<text x="16" y="15.5" font-size="14" font-weight="bold" '
            f'text-anchor="middle" fill="#183f66">{code}</text>',
            f'<text x="39" y="16" font-size="16"{fit}>{total}</text>',
            '</g>',
        ])
    svg.append(f'<text x="12" y="{height - 12}" font-size="16">Pageviews: {pageviews}</text>')
    svg.append("</svg>")
    return "\n".join(svg) + "\n"


if __name__ == "__main__":
    from argparse import ArgumentParser
    import json
    from pathlib import Path

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    image = render(json.loads(args.snapshot.read_text(encoding="utf-8")))
    with args.output.open("x", encoding="utf-8") as file:
        file.write(image)
