"""Build versioned map tiles from the original geographic data (Python 3.9+)."""

from hashlib import sha256
import json
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[2] / "assets" / "visitor-map"
LAYERS = {"admin": ("lines", "labels"), "detail": ("rivers", "lakes", "places")}


def cells(kind, row):
    """Assign whole features to all intersecting 60-degree terrain cells."""
    if kind in ("labels", "places"):
        xs, ys = row[:1], row[1:2]
    else:
        start = 0 if kind == "lines" else 1
        xs, ys = row[start::2], row[start + 1::2]
    left, right = (min(5, int((x + 180) // 60)) for x in (min(xs), max(xs)))
    top, bottom = (min(2, int((90 - y) // 60)) for y in (max(ys), min(ys)))
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            yield x, y


def build(assets):
    source = json.loads((assets / "regions.json").read_bytes())
    files = {}
    for layer, kinds in LAYERS.items():
        tiles = {(x, y): {kind: [] for kind in kinds} for x in range(6) for y in range(3)}
        for kind in kinds:
            # Stable indices preserve the original drawing and label priority order.
            for index, row in enumerate(source[kind]):
                for cell in cells(kind, row):
                    tiles[cell][kind].append([index, row])
        for (x, y), data in tiles.items():
            text = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            files[f"{layer}-{x}-{y}.json"] = text.encode("utf-8")

    digest = sha256()
    for name, content in sorted(files.items()):
        digest.update(name.encode("ascii"))
        digest.update(content)
    folder = assets / ("regions-" + digest.hexdigest()[:12])
    folder.mkdir(exist_ok=True)
    for name, content in files.items():
        (folder / name).write_bytes(content)
    return folder


if __name__ == "__main__":
    print(build(ASSETS))
