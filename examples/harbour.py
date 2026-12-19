"""Real ships in New York harbour: two trackers read one cut of NOAA / BOEM AIS reports.

The data is real. `examples/data/harbour_ais.csv` holds 1,529 AIS position reports from 193 ships in the Upper
Bay of New York and New Jersey, 14:15 to 14:35 UTC (10:15 local) on Wednesday 2024-09-11, cut by
`scripts/make_ais.py` from NOAA and BOEM's MarineCadastre daily file for that day (public domain). The shoreline
drawn under the ships is `examples/data/harbour_coast.json`, a simplified cut of the US Census Bureau's TIGER/Line
water polygons (public domain), made by the same script. This file rebuilds `examples/harbour.ssr` from those two
committed files, with no network access, so the recording and every number quoted from it is reproducible.

There is no truth. Each ship sends its own position, speed and course, and the extract has no other source, so the
story can only say what the reports show: how far each report is from where each tracker expected it (NIS), the
ANIS alert built from that, which tracks coast because a ship sent no report in a scan, and which ships were
moving. A ship's broadcast speed and course are read as a description of what it was doing (stopped, steady or
changing speed or course between two reports), not as the truth about its position.

The scans are 30 s apart. A ship that sent a report in a scan is updated at the time of its report (the latest
one, if there are two) and its estimate is then predicted forward to the scan time, so every track is drawn at
the scan time. A ship with no report in a scan is predicted forward ("coasts"). AIS carries the ship's MMSI, so
reports belong to a track without any data association; this sample is not about association. A track with no
report for 5 minutes is deleted (the same for both). The filter is a constant-velocity Kalman filter on a
[east, v east, north, v north] state, a position measurement with 10 m noise, and a prior velocity from the ship's
speed and course when it sends them. Both trackers are the same code. They differ only in the process noise q:

* Tracker A, "Aircraft tuning", q = 0.01 (m/s^2)^2/Hz. A nearly straight and steady path suits a cruising
  aircraft: over a 60 s gap it allows about 0.8 m/s of velocity change.
* Tracker B, "Harbour tuning", q = 0.5. Tugs and ferries stop, start and turn within a minute: over a 60 s gap q = 0.5
  allows about 5 m/s, a harbour speed.

Run `python examples/harbour.py` to watch it, `--record` to rebuild examples/harbour.ssr from the committed extract.
`build_recording()` returns the file's bytes. The file is reproduced byte for byte on the platform that wrote it
(Windows). Elsewhere LAPACK rounding changes low bits, so the layout and the A-versus-B result are the same but not
every byte. To cut the extract again, see `scripts/make_ais.py`.
"""

import argparse
import csv
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.stats import chi2
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.types.update import GaussianStateUpdate
from stonesoup.updater.kalman import KalmanUpdater

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adsb_live import enu  # noqa: E402

from stonesoup_webgpu.monitor import _frames  # noqa: E402
from stonesoup_webgpu.reader import decode_message  # noqa: E402
from stonesoup_webgpu_codec import pack_recording  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
AIS = DATA / "harbour_ais.csv"
COAST = DATA / "harbour_coast.json"
ORIGIN = (40.66, -74.04, "NYC")  # latitude, longitude, name: the middle of the Upper Bay
INTERVAL = 30.0  # seconds between scans
SIGMA = 2.0  # metres, position noise of one AIS report
Q_A, Q_B = 0.01, 0.2
NAMES = ["Aircraft tuning", "Harbour tuning"]
DELETE_AFTER = 300.0  # seconds without a report
KNOT = 0.514444  # metres per second
STOPPED = 0.5  # knots: at or under this a ship is stopped (moored, anchored or drifting)
LONG_GAP = 180.0  # seconds: a silence this long is a reporting gap
MINUTES = 20
START = datetime(2024, 9, 11, 14, 15, tzinfo=timezone.utc)  # the extract's first second
END = START + timedelta(minutes=MINUTES)
MOVING = 2.0  # knots: at or over this a ship is under way
CHANGE_SPEED, CHANGE_COURSE = 2.0, 15.0  # knots, degrees: more than this between two reports is a change
ATTRIBUTION = "Data: NOAA / BOEM MarineCadastre AIS (public domain); shoreline: US Census TIGER (public domain)"


def load(path=AIS):
    """The extract's reports as dicts, in time order."""
    with open(path, encoding="utf8", newline="") as f:
        rows = list(csv.DictReader(line for line in f if not line.startswith("#")))
    out = []
    for r in rows:
        when = datetime.fromisoformat(r["time"]).replace(tzinfo=timezone.utc)
        sog, cog = float(r["sog_kn"]), float(r["cog"])
        out.append(
            {
                "mmsi": r["mmsi"],
                "time": when,
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "sog": None if sog >= 102.3 else sog,
                "cog": None if cog >= 360 else cog,
                "name": r["name"],
                "type": r["type"],
            }
        )
    out.sort(key=lambda r: (r["time"], r["mmsi"]))
    return out


def labels(reports):
    """One label per ship, at most 16 characters: its name, or its MMSI, with the MMSI's end when names collide."""
    ships = {}
    for r in reports:
        ships.setdefault(r["mmsi"], r["name"])
    base = {m: (n or m)[:16] for m, n in ships.items()}
    counts = {}
    for b in base.values():
        counts[b] = counts.get(b, 0) + 1
    return {m: (b if counts[b] == 1 else f"{b[:10]} {m[-5:]}") for m, b in base.items()}


class Scans:
    """The detector: (scan time, {mmsi: latest report}) every INTERVAL seconds over the extract."""

    def __init__(self, reports):
        self.reports = reports
        self.start = START
        self.count = round(MINUTES * 60 / INTERVAL)
        self.names = labels(reports)

    def __iter__(self):
        index = 0
        for k in range(1, self.count + 1):
            stamp = self.start + timedelta(seconds=INTERVAL * k)
            latest = {}
            while index < len(self.reports) and self.reports[index]["time"] < stamp:
                latest[self.reports[index]["mmsi"]] = self.reports[index]
                index += 1
            yield stamp, latest


class Ships:
    """A constant-velocity Kalman filter per ship, behind the update_tracker(time, detections) interface."""

    def __init__(self, q, names, detector=None):
        self.detector = detector
        self.names = names
        self.predictor = KalmanPredictor(CombinedLinearGaussianTransitionModel([ConstantVelocity(q)] * 2))
        self.updater = KalmanUpdater()
        self.model = LinearGaussian(4, [0, 2], np.diag([SIGMA**2, SIGMA**2]))
        self.ships = {}  # mmsi -> [filter state, Track, time of the last report]

    def prior(self, report):
        speed = (report["sog"] or 0.0) * KNOT
        angle = math.radians(report["cog"] or 0.0)
        known = report["sog"] is not None and report["cog"] is not None
        sd = 1.0 if known else 10.0
        east, north = enu(ORIGIN[:2], report["lat"], report["lon"], 0)[:2]
        v = (speed * math.sin(angle), speed * math.cos(angle)) if known else (0.0, 0.0)
        return GaussianState(
            [[east], [v[0]], [north], [v[1]]], np.diag([1000.0**2, sd**2, 1000.0**2, sd**2]), report["time"]
        )

    def update_tracker(self, stamp, reports):
        for mmsi, report in reports.items():
            east, north = enu(ORIGIN[:2], report["lat"], report["lon"], 0)[:2]
            name = self.names[mmsi]
            detection = Detection(
                [[east], [north]], timestamp=report["time"], measurement_model=self.model, metadata={"name": name}
            )
            if mmsi in self.ships:
                state, track, _ = self.ships[mmsi]
            else:
                state, track = self.prior(report), Track(id=mmsi)
            prediction = self.predictor.predict(state, timestamp=report["time"])
            hypothesis = SingleHypothesis(prediction, detection)
            update = self.updater.update(hypothesis)
            self.ships[mmsi] = [update, track, report["time"]]
            # Report the estimate at the scan time, keeping the update's innovation for the NIS.
            now = self.predictor.predict(update, timestamp=stamp)
            track.append(GaussianStateUpdate(now.state_vector, now.covar, update.hypothesis, timestamp=stamp))
        out = set()
        for mmsi, (state, track, last) in list(self.ships.items()):
            if (stamp - last).total_seconds() > DELETE_AFTER:
                del self.ships[mmsi]
                continue
            if mmsi not in reports:
                track.append(self.predictor.predict(state, timestamp=stamp))
            del track.states[:-4]
            out.add(track)
        return stamp, out


def trackers(reports=None):
    scans = Scans(reports or load())
    return Ships(Q_A, scans.names, scans), Ships(Q_B, scans.names)


def packets(reports=None, metadata=None):
    a, b = trackers(reports)
    return [p for p, _, _ in _frames(a, compare=b, coast=True, metadata=metadata)]


def overlays(path=COAST):
    data = json.loads(Path(path).read_text(encoding="utf8"))
    return [
        {"kind": "coast", "points": line, **({"name": "Shoreline"} if i == 0 else {})}
        for i, line in enumerate(data["lines"])
    ]


def sd(row):
    """One standard deviation of position (metres) in the horizontal plane."""
    return float(np.sqrt((row.cov[0] + row.cov[3]) / 2))


def kind_of(before, now):
    """What a ship did between two of its reports, from the speed and course it broadcast in each."""
    s0, s1 = before["sog"], now["sog"]
    if s0 is None or s1 is None:
        return "unknown"
    if max(s0, s1) <= STOPPED:
        return "stopped"
    turn = 0.0
    if before["cog"] is not None and now["cog"] is not None:
        turn = abs((now["cog"] - before["cog"] + 180) % 360 - 180)
    steady = min(s0, s1) >= MOVING and abs(s1 - s0) < CHANGE_SPEED and turn < CHANGE_COURSE
    return "steady" if steady else "change"


def analysis(frames, meta, reports=None):
    """The numbers the story quotes, read from the decoded frames, their metadata and the committed extract.

    A track-scan is one track in one scan. It is "updated" when its ship sent a report in the scan and
    "coasting" when it did not. Every updated track-scan except a ship's first is put in one group by what the
    ship did between its previous report and this one (`kind_of`): stopped, steady, or changed speed or course.
    """
    reports = reports or load()
    scans = list(Scans(reports))
    names = labels(reports)
    inverse = {label: mmsi for mmsi, label in names.items()}
    by = {}
    for r in reports:
        by.setdefault(r["mmsi"], []).append(r)
    times = [f.time for f in frames]
    # Row IDs differ between A and B; the labels are unique, so they name the ship.
    ships = [{int(i): inverse[label] for i, label in meta[key].items()} for key in ("labels", "compare_labels")]
    kinds = {"stopped": [], "steady": [], "change": [], "unknown": []}
    coasting = [[0] * len(frames) for _ in (0, 1)]
    for i, frame in enumerate(frames):
        rows = [{ships[s][r.id]: r for r in frame.pair[s].tracks} for s in (0, 1)]
        for s in (0, 1):
            coasting[s][i] = sum(1 for r in rows[s].values() if r.flags & 2)
        for mmsi, ra in rows[0].items():
            if ra.flags & 2:
                continue
            report = scans[i][1][mmsi]
            earlier = [r for r in by[mmsi] if r["time"] < report["time"]]
            if not earlier:
                continue
            kinds[kind_of(earlier[-1], report)].append(
                {
                    "mmsi": mmsi,
                    "name": names[mmsi],
                    "frame": i,
                    "rows": (ra, rows[1][mmsi]),
                    "before": earlier[-1],
                    "report": report,
                    "gap": (report["time"] - earlier[-1]["time"]).total_seconds(),
                }
            )
    kinds["all"] = [x for k in ("stopped", "steady", "change", "unknown") for x in kinds[k]]
    out = {"times": times, "interval": INTERVAL, "scans": len(frames), "kinds": kinds}
    for kind, items in kinds.items():
        limit = [chi2.ppf(0.95, x["rows"][0].dof) for x in items]
        out[kind] = {
            "scans": len(items),
            "tracks": len({x["mmsi"] for x in items}),
            "alerts": [sum(x["rows"][s].flags & 1 for x in items) for s in (0, 1)],
            "nis": [float(np.mean([x["rows"][s].nis for x in items])) if items else 0.0 for s in (0, 1)],
            "high": [sum(x["rows"][s].nis > lim for x, lim in zip(items, limit)) for s in (0, 1)],
            "sd": [float(np.mean([sd(x["rows"][s]) for x in items])) if items else 0.0 for s in (0, 1)],
            "items": items,
        }
    moving = {m for m, g in by.items() if max(r["sog"] or 0.0 for r in g) >= MOVING}
    stopped = {m for m, g in by.items() if max(r["sog"] or 0.0 for r in g) <= STOPPED}
    both = {m for m, g in by.items() if min(r["sog"] or 0.0 for r in g) <= STOPPED and m in moving}
    out["ships"] = {"all": len(by), "stopped": len(stopped), "moving": len(moving), "changed": len(both)}
    out["reports"] = len(reports)
    gaps = sorted((b["time"] - a["time"]).total_seconds() for g in by.values() for a, b in zip(g, g[1:]))
    out["report_gap"] = {"median": gaps[len(gaps) // 2], "longest": gaps[-1]}
    out["coasting"] = {
        "scans": coasting[0],
        "total": sum(coasting[0]),
        "same": coasting[0] == coasting[1],
        "most": max(range(len(frames)), key=lambda i: (coasting[0][i], -i)),
    }
    out["track_scans"] = sum(len(f.pair[0].tracks) for f in frames)
    out["max_tracks"] = max(len(f.pair[0].tracks) for f in frames)
    # Ships that stopped or got under way between two reports: the track-scan where A's NIS is highest.
    stops = [
        x for x in kinds["change"] if min(x["before"]["sog"], x["report"]["sog"]) <= STOPPED
        and max(x["before"]["sog"], x["report"]["sog"]) >= MOVING
    ]
    out["stops"] = {
        "scans": len(stops),
        "alerts": [sum(x["rows"][s].flags & 1 for x in stops) for s in (0, 1)],
        "nis": [float(np.mean([x["rows"][s].nis for x in stops])) for s in (0, 1)],
    }
    out["peak"] = max(stops, key=lambda x: (x["rows"][0].nis, -x["frame"]))
    # Ships that were under way at their last report and then sent nothing for at least LONG_GAP seconds.
    silent = [x for x in kinds["all"] if x["gap"] >= LONG_GAP and (x["before"]["sog"] or 0.0) >= MOVING]
    out["silent"] = {
        "scans": len(silent),
        "alerts": [sum(x["rows"][s].flags & 1 for x in silent) for s in (0, 1)],
        "nis": [float(np.mean([x["rows"][s].nis for x in silent])) for s in (0, 1)],
    }
    out["after_gap"] = max(silent, key=lambda x: (x["rows"][0].nis, -x["frame"]))
    out["ids"] = ships
    return out


def alignment(reports=None, path=COAST):
    """How the drawn shoreline sits against the reports, in the same ENU frame the viewer projects into."""
    reports = reports or load()
    lines = json.loads(Path(path).read_text(encoding="utf8"))["lines"]
    starts, ends = [], []
    for line in lines:
        points = [enu(ORIGIN[:2], lat, lon, 0)[:2] for lat, lon in line]
        starts += points[:-1]
        ends += points[1:]
    a, b = np.array(starts), np.array(ends)
    along = b - a

    def distance(report):
        p = np.array(enu(ORIGIN[:2], report["lat"], report["lon"], 0)[:2])
        t = np.clip(((p - a) * along).sum(1) / np.maximum((along * along).sum(1), 1e-9), 0, 1)
        return float(np.sqrt(((p - (a + t[:, None] * along)) ** 2).sum(1)).min())

    by = {}
    for r in reports:
        by.setdefault(r["mmsi"], []).append(r)
    stopped = [g for g in by.values() if max(r["sog"] or 0.0 for r in g) <= STOPPED]
    near = [float(np.median([distance(r) for r in g])) <= 100.0 for g in stopped]
    fast = [distance(r) for r in reports if (r["sog"] or 0.0) >= 5.0]
    return {
        "stopped": len(stopped),
        "stopped_near": sum(near) / len(near),
        "fast": len(fast),
        "fast_close": sum(1 for d in fast if d < 10.0),
    }


def story(frames, meta, reports=None):
    reports = reports or load()
    info = analysis(frames, meta, reports)
    t = info["times"]
    change, steady, stopped = info["change"], info["steady"], info["stopped"]
    ships, stops, silent = info["ships"], info["stops"], info["silent"]
    peak, gap, most = info["peak"], info["after_gap"], info["coasting"]["most"]
    limit = chi2.ppf(0.95, peak["rows"][0].dof)

    def row_id(x, side):
        return next(i for i, m in info["ids"][side].items() if m == x["mmsi"])

    def say(x):
        b, r = x["before"], x["report"]
        text = f"{b['sog']:.1f} to {r['sog']:.1f} knots"
        if b["cog"] is not None and r["cog"] is not None and min(b["sog"], r["sog"]) >= MOVING:
            text += f", course {b['cog']:.0f} to {r['cog']:.0f} degrees"
        return text + f" in {x['gap']:.0f} s"

    def inside(row):
        return "inside" if row.nis <= limit else "still above"

    def alert(row):
        return "on" if row.flags & 1 else "off"

    ra, rb = peak["rows"]
    ga, gb = gap["rows"]
    start = START
    captions = [
        {
            "time": 0.0,
            "text": (
                f"Real data: {info['reports']:,} AIS reports from {ships['all']} ships in New York's Upper Bay, "
                f"{start:%H:%M} to {start + timedelta(minutes=MINUTES):%H:%M} UTC on {start.day} Sep {start.year}, scanned every "
                f"{INTERVAL:g} s. Both trackers read the same reports and differ only in process noise. No truth: only NIS, alerts "
                "and coasting show."
            ),
        },
        {
            "time": 0.0,
            "text": (
                f"{ships['stopped']} ships sent under {STOPPED:g} knot in every report (moored, anchored or drifting) and "
                f"{ships['moving']} passed {MOVING:g} knots, {ships['changed']} of them also stopped. The median gap between "
                f"reports is {info['report_gap']['median']:.0f} s, so most tracks coast in any one scan."
            ),
        },
        {
            "time": t[peak["frame"]],
            "tracker": "a",
            "track": row_id(peak, 0),
            "text": (
                f"{peak['name']} stopped: {say(peak)}. A expects a steady line: NIS {ra.nis:.0f} against a 95% limit of "
                f"{limit:.1f}, ANIS alert {alert(ra)}."
            ),
        },
        {
            "time": t[peak["frame"]],
            "tracker": "b",
            "track": row_id(peak, 1),
            "text": (
                f"The same scan on B: NIS {rb.nis:.1f}, {inside(rb)} the limit, ANIS alert {alert(rb)}. B allows several metres "
                f"per second of speed change between reports, with a position uncertainty of {sd(rb):.0f} m against A's "
                f"{sd(ra):.0f} m."
            ),
        },
        {
            "time": t[gap["frame"]],
            "tracker": "a",
            "track": row_id(gap, 0),
            "text": (
                f"Reporting gap: {gap['name']} was at {gap['before']['sog']:.1f} knots, sent no report for {gap['gap'] / 60:.1f} min "
                f"and came back at {gap['report']['sog']:.1f}. Both predicted it forward. NIS on its return: A {ga.nis:.1f} "
                f"({sd(ga):.0f} m), B {gb.nis:.2f} ({sd(gb):.0f} m). "
                f"Over {silent['scans']} such returns A alerts on {silent['alerts'][0]}, B on {silent['alerts'][1]}."
            ),
        },
        {
            "time": t[most],
            "tracker": "a",
            "text": (
                f"Coasting: {info['coasting']['scans'][most]} of {len(frames[most].pair[0].tracks)} tracks have no new report in "
                f"this scan, so each is predicted forward and carries no new NIS. {info['coasting']['total']} of "
                f"{info['track_scans']} track-scans coast, the same ones for A and B."
            ),
        },
        {
            "time": t[-2],
            "tracker": "a",
            "text": (
                f"Ships that changed speed or course between two reports ({change['scans']} track-scans, {change['tracks']} ships): "
                f"A alerts on {change['alerts'][0]} (mean NIS {change['nis'][0]:.1f}), B on {change['alerts'][1]} "
                f"({change['nis'][1]:.1f}). Stopped ships ({stopped['scans']}): A alerts on {stopped['alerts'][0]}, B on "
                f"{stopped['alerts'][1]}."
            ),
        },
        {
            "time": t[-1],
            "tracker": "b",
            "text": (
                f"B is not specific to stops. On ships holding a steady speed ({steady['scans']} track-scans) its mean NIS is "
                f"{steady['nis'][1]:.2f} against A's {steady['nis'][0]:.1f} (2 is right), with {steady['sd'][1] / steady['sd'][0]:.1f} "
                "times the position uncertainty. A looser filter also hides errors."
            ),
        },
    ]
    return {
        "title": "Real ships in New York harbour",
        "question": (
            "Real AIS positions, no truth. When a ship stops or turns, does a tracker built for aircraft notice, and "
            "what does one built for harbour traffic cost?"
        ),
        "captions": sorted(captions, key=lambda c: c["time"]),
    }


def build_recording():
    """Return the bytes of examples/harbour.ssr."""
    reports = load()
    info = {}
    raw = packets(reports, info)
    info.update(
        format_version=2,
        scenario=f"AIS New York harbour: {NAMES[0]} vs {NAMES[1]}",
        filters=NAMES,
        comparison="trackers",
        attribution=ATTRIBUTION,
        rate_hz=1 / INTERVAL,
        frame_count=len(raw),
        origin={"lat": ORIGIN[0], "lon": ORIGIN[1], "name": ORIGIN[2]},
    )
    frames = [decode_message(p) for p in raw]
    return pack_recording(raw, info, story=story(frames, info, reports), overlays=overlays())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true", help="rebuild harbour.ssr from the committed extract")
    args = parser.parse_args()
    if args.record:
        Path(__file__).with_name("harbour.ssr").write_bytes(build_recording())
    else:
        from stonesoup_webgpu import monitor

        reports = load()
        meta = {}
        frames = [decode_message(p) for p in packets(reports, meta)]
        a, b = trackers(reports)
        monitor(a, compare=b, name=NAMES[0], compare_name=NAMES[1], rate_hz=1 / INTERVAL, attribution=ATTRIBUTION,
                origin=ORIGIN, overlays=overlays(), story=story(frames, meta, reports))
