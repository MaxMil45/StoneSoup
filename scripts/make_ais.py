"""Cut the harbour extract for examples/harbour.py from a day of NOAA / BOEM MarineCadastre AIS data.

AIS (Automatic Identification System) is the position report every large ship and many small ones broadcast.
NOAA and BOEM publish one zipped CSV per day for US waters, in the public domain (US government work):
https://coast.noaa.gov/htdata/CMSP/AISDataHandler/2024/AIS_2024_09_11.zip (363 MB, 992 MB unzipped; the
sample was cut from this file). The download is never committed. This script reads it once and writes a
small extract, which is what examples/harbour.py builds the recording from:

    curl -O https://coast.noaa.gov/htdata/CMSP/AISDataHandler/2024/AIS_2024_09_11.zip
    python scripts/make_ais.py AIS_2024_09_11.zip
    python scripts/make_ais.py AIS_2024_09_11.zip --shoreline tl_2024_36061_areawater.zip ...

The first form writes examples/data/harbour_ais.csv: the reports inside BOX (the Upper Bay of New York and New
Jersey) between START and START + MINUTES, one row per report, keeping only the columns the example reads.
The second also writes examples/data/harbour_coast.json, a simplified shoreline from the US Census Bureau's
TIGER/Line Area Hydrography files (public domain, US government work), one zip per county, such as
https://www2.census.gov/geo/tiger/TIGER2024/AREAWATER/tl_2024_36061_areawater.zip. The counties for this
box are 36061, 36047, 36085, 36081 (New York) and 34017, 34039, 34003, 34013 (New Jersey). Water polygons
are cut at county lines, so an edge that two polygons share is in the middle of the water: it is dropped, and
what is left is the shoreline. Natural Earth's coastline was tried first and put the ships on land (its 10 m
line has a vertex every few kilometres here).

The input is untrusted data: it is read as a stream, row by row, with every field checked, and nothing in it is
executed. Run the script with `python -I` when it is not your own download. It needs only the standard library.
"""

import argparse
import csv
import io
import json
import math
import struct
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AIS_OUT = ROOT / "examples" / "data" / "harbour_ais.csv"
COAST_OUT = ROOT / "examples" / "data" / "harbour_coast.json"

START = "2024-09-11T14:15:00"  # UTC; 10:15 in New York (a Wednesday morning)
MINUTES = 20
BOX = (40.60, 40.72, -74.12, -73.98)  # south, north, west, east: the Upper Bay, the Narrows and the lower Hudson
COLUMNS = ("mmsi", "time", "lat", "lon", "sog_kn", "cog", "name", "type")
SOURCE = "https://coast.noaa.gov/htdata/CMSP/AISDataHandler/2024/AIS_2024_09_11.zip"
NOTE = (
    "# Source: NOAA Office for Coastal Management and BOEM, MarineCadastre.gov AIS data, 2024-09-11 "
    f"({SOURCE}).",
    "# Licence: public domain (US government work). Rows are the reports inside the box "
    f"{BOX[0]}..{BOX[1]} N, {BOX[2]}..{BOX[3]} E from {START} UTC for {MINUTES} minutes, unchanged except that "
    "unused columns were dropped and names were cut to 20 printable characters.",
    "# Columns: mmsi (9-digit ship identifier), UTC time, latitude and longitude (degrees), speed over ground "
    "(knots, 102.3 = not available), course over ground (degrees, 360 = not available), name, AIS ship type.",
    "# Made by scripts/make_ais.py. Names and MMSI numbers are as broadcast.",
)
MAX_UNZIPPED = 4 * 1024**3
SIMPLIFY_M = 8.0  # Douglas-Peucker tolerance for the shoreline
MIN_CHAIN_M = 150.0
MAX_LINES = 32
M_PER_DEGREE = 111_320.0


def lines_of(path):
    """Yield the decoded text lines of a CSV, or of the one CSV inside a zip."""
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            members = [i for i in z.infolist() if i.filename.lower().endswith(".csv") and not i.is_dir()]
            if len(members) != 1:
                sys.exit(f"{path}: expected one .csv inside, found {len(members)}")
            if members[0].file_size > MAX_UNZIPPED:
                sys.exit(f"{path}: the CSV is larger than {MAX_UNZIPPED} bytes, refusing to read it")
            with z.open(members[0]) as raw:
                yield from io.TextIOWrapper(raw, encoding="utf8", errors="replace", newline="")
    else:
        with open(path, encoding="utf8", errors="replace", newline="") as f:
            yield from f


def number(text, low, high):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if low <= value <= high and math.isfinite(value) else None


def clean_name(text):
    return "".join(c for c in (text or "") if c.isascii() and c.isprintable()).strip()[:20]


def extract(path):
    """The rows inside BOX and the time window, sorted by time and ship, with duplicates removed."""
    south, north, west, east = BOX
    low = START
    high = (_add_minutes(START, MINUTES))
    rows, seen = [], set()
    for row in csv.DictReader(lines_of(path)):
        stamp = (row.get("BaseDateTime") or "")[:19]
        if not (low <= stamp < high) or len(stamp) != 19:
            continue
        lat, lon = number(row.get("LAT"), -90, 90), number(row.get("LON"), -180, 180)
        mmsi = (row.get("MMSI") or "").strip()
        if lat is None or lon is None or not (south <= lat <= north and west <= lon <= east):
            continue
        if not (mmsi.isdigit() and len(mmsi) == 9) or (mmsi, stamp) in seen:
            continue
        sog = number(row.get("SOG"), 0, 102.3)
        cog = number(row.get("COG"), 0, 360)
        if sog is None or cog is None:
            continue
        seen.add((mmsi, stamp))
        kind = (row.get("VesselType") or "").strip()
        rows.append(
            (mmsi, stamp, f"{lat:.5f}", f"{lon:.5f}", f"{sog:g}", f"{cog:g}", clean_name(row.get("VesselName")),
             kind if kind.isdigit() else "")
        )
    rows.sort(key=lambda r: (r[1], r[0]))
    return rows


def _add_minutes(stamp, minutes):
    from datetime import datetime, timedelta

    return (datetime.fromisoformat(stamp) + timedelta(minutes=minutes)).isoformat()


def write_ais(rows, out=AIS_OUT):
    with open(out, "w", encoding="utf8", newline="") as f:
        f.write("\n".join(NOTE) + "\n")
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)


# --- shoreline -------------------------------------------------------------------------------------------------


def rings(data):
    """Yield each ring or part (a list of (lat, lon)) of the polygon and polyline records of a .shp file."""
    pos = 100
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">i", data[pos + 4 : pos + 8])
        body = data[pos + 8 : pos + 8 + 2 * length]
        pos += 8 + 2 * length
        if len(body) < 44 or struct.unpack("<i", body[:4])[0] not in (3, 5):
            continue
        parts, count = struct.unpack("<2i", body[36:44])
        if not (0 <= parts <= 100_000 and 0 <= count <= 10_000_000) or len(body) < 44 + 4 * parts + 16 * count:
            continue
        starts = struct.unpack(f"<{parts}i", body[44 : 44 + 4 * parts]) + (count,)
        flat = struct.unpack(f"<{2 * count}d", body[44 + 4 * parts : 44 + 4 * parts + 16 * count])
        points = [(flat[2 * i + 1], flat[2 * i]) for i in range(count)]
        for a, b in zip(starts, starts[1:]):
            if 0 <= a <= b <= count:
                yield points[a:b]


def read_shp(path):
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            names = [i for i in z.infolist() if i.filename.lower().endswith(".shp")]
            if len(names) != 1 or names[0].file_size > 512 * 1024**2:
                sys.exit(f"{path}: expected one .shp of reasonable size")
            return z.read(names[0])
    return path.read_bytes()


def metres(a, b, lat0):
    return math.hypot((a[0] - b[0]) * M_PER_DEGREE, (a[1] - b[1]) * M_PER_DEGREE * math.cos(math.radians(lat0)))


def simplify(points, tolerance, lat0):
    """Douglas-Peucker in a local flat projection."""
    k = math.cos(math.radians(lat0))
    flat = [(p[1] * M_PER_DEGREE * k, p[0] * M_PER_DEGREE) for p in points]
    keep = [False] * len(flat)
    keep[0] = keep[-1] = True
    stack = [(0, len(flat) - 1)]
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = flat[i], flat[j]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        far, index = -1.0, None
        for t in range(i + 1, j):
            x, y = flat[t]
            d = abs((x - x1) * dy - (y - y1) * dx) / length if length > 1e-6 else math.hypot(x - x1, y - y1)
            if d > far:
                far, index = d, t
        if index is not None and far > tolerance:
            keep[index] = True
            stack += [(i, index), (index, j)]
    return [p for p, k in zip(points, keep) if k]


def shoreline(paths):
    """Shoreline chains inside BOX: ring edges that only one polygon has, joined end to end and simplified."""
    south, north, west, east = BOX
    lat0 = (south + north) / 2
    count = Counter()
    for path in paths:
        for ring in rings(read_shp(path)):
            for a, b in zip(ring, ring[1:]):
                if all(south <= p[0] <= north and west <= p[1] <= east for p in (a, b)):
                    count[(a, b) if a <= b else (b, a)] += 1
    edges = [e for e, n in count.items() if n == 1]
    neighbours = defaultdict(list)
    for a, b in edges:
        neighbours[a].append(b)
        neighbours[b].append(a)
    used = set()
    chains = []

    def walk(start, first):
        chain = [start, first]
        used.add(frozenset((start, first)))
        while len(neighbours[chain[-1]]) == 2:
            following = [n for n in neighbours[chain[-1]] if frozenset((chain[-1], n)) not in used]
            if not following:
                break
            used.add(frozenset((chain[-1], following[0])))
            chain.append(following[0])
        return chain

    # Start at the ends and junctions first, so an open chain is not split in the middle.
    for node in sorted(neighbours, key=lambda n: (len(neighbours[n]) == 2, n)):
        for other in sorted(neighbours[node]):
            if frozenset((node, other)) not in used:
                chains.append(walk(node, other))
    chains = [c for c in chains if sum(metres(a, b, lat0) for a, b in zip(c, c[1:])) >= MIN_CHAIN_M]
    chains.sort(key=lambda c: -sum(metres(a, b, lat0) for a, b in zip(c, c[1:])))
    return [[[round(p[0], 6), round(p[1], 6)] for p in simplify(c, SIMPLIFY_M, lat0)] for c in chains[:MAX_LINES]]


def write_coast(lines, paths, out=COAST_OUT):
    data = {
        "source": "US Census Bureau TIGER/Line Shapefiles 2024, Area Hydrography (AREAWATER), files "
        + ", ".join(Path(p).name for p in paths)
        + " (https://www2.census.gov/geo/tiger/TIGER2024/AREAWATER/)",
        "licence": "Public domain (US government work).",
        "method": "Ring edges shared by two water polygons (county boundaries in the water) were dropped, the rest "
        f"joined into lines, cut to the box, the {MAX_LINES} longest kept, simplified to {SIMPLIFY_M:g} m "
        "(Douglas-Peucker). Made by scripts/make_ais.py.",
        "box": list(BOX),
        "lines": lines,
    }
    out.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ais", help="the downloaded AIS_YYYY_MM_DD.zip (or its .csv)")
    parser.add_argument("--shoreline", nargs="+", metavar="ZIP", help="TIGER AREAWATER zips: also write the coast")
    args = parser.parse_args()
    rows = extract(args.ais)
    if not rows:
        sys.exit("no reports in the box and window: is this the 2024-09-11 file?")
    write_ais(rows)
    ships = {r[0] for r in rows}
    print(f"{AIS_OUT}: {len(rows)} reports from {len(ships)} ships, {AIS_OUT.stat().st_size} bytes")
    if args.shoreline:
        lines = shoreline(args.shoreline)
        write_coast(lines, args.shoreline)
        print(f"{COAST_OUT}: {len(lines)} lines, {sum(map(len, lines))} points, {COAST_OUT.stat().st_size} bytes")


if __name__ == "__main__":
    main()
