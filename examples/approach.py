"""Real aircraft near London Heathrow: two trackers read one recorded set of adsb.lol polls.

The data is real. `examples/data/approach_capture.json` holds 50 polls of adsb.lol's `/v2/point` endpoint for
30 nautical miles around Heathrow, taken once on 2026-12-19 from 13:11 UTC (about 4 minutes, with the aircraft
on approach to runways 27L and 27R in a westerly wind), trimmed to the fields `adsb_live.scans` reads. adsb.lol
data is published under the ODbL, and the file says so. This script rebuilds `examples/approach.ssr` from that
file, with no network access, so the recording and every number quoted from it is reproducible.

Both trackers are `adsb_live.scans` (a constant-velocity Kalman filter on the polls, each position corrected
for its reported age) reading the same polls, and they differ only in the process noise:

* Tracker A, "Today's tracker", is adsb_live exactly as it is: acceleration noise q = (1, 1, 0.2) for east,
  north and up. Over a 5 s poll that allows about 2.2 m/s of horizontal velocity drift.
* Tracker B, "Turn-tolerant", raises the horizontal q to 25. An aircraft turning onto final at about 72 m/s
  and 3 degrees per second needs about 3.8 m/s^2 sideways, which is about 19 m/s of velocity change over a
  poll, and q = 25 allows about 11 m/s. The vertical q stays at 0.2.

There is no truth, so the comparison is about innovation statistics only: NIS (how far each new position is
from the prediction, in units of the predicted uncertainty), the ANIS alert built from it, coasting
(aircraft that are in no poll are predicted forward), and the gaps in the data. B is not an IMM or a
constant-turn filter, for the reasons given in `manoeuvre.py`: the wire format carries one Gaussian per track.
Raising q is not specific to turns. It also lowers NIS in straight flight, where it leaves B conservative, and
`analysis()` measures both so that the story can say so.

Callsigns are as broadcast. The runways come from OurAirports `runways.csv` (public domain, retrieved
2026-12-19, airport EGLL), which lists each runway's two thresholds. Placed against the capture's own ADS-B
positions, aircraft below 350 ft and faster than 90 kn lie within 6 m of those lines' centrelines.

Run `python examples/approach.py` to watch it, `--record` to rebuild examples/approach.ssr from the capture, and
`--capture` to poll adsb.lol again and replace the capture (see docs/gallery.md; do this rarely and keep the
default 5 s interval, because the API rate limits). `build_recording()` returns the file's bytes. The file is
reproduced byte for byte on the platform that wrote it (Windows). Elsewhere LAPACK rounding changes low bits, so
the layout and the A-versus-B result are the same but not every byte.
"""

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path

import numpy as np
from scipy.stats import chi2

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adsb_live import AIRPORTS, CREDIT, feed, scans  # noqa: E402

from stonesoup_webgpu.monitor import _frames  # noqa: E402
from stonesoup_webgpu.reader import decode_message  # noqa: E402
from stonesoup_webgpu_codec import pack_recording  # noqa: E402

DATA = Path(__file__).resolve().parent / "data" / "approach_capture.json"
KEEP = ("hex", "flight", "r", "lat", "lon", "alt_geom", "alt_baro", "seen_pos", "gs", "track", "geom_rate",
        "baro_rate", "nac_p")
AIRPORT = "LHR"
Q_A = (1.0, 1.0, 0.2)  # adsb_live's own process noise
Q_B = (25.0, 25.0, 0.2)
NAMES = ["Today's tracker", "Turn-tolerant"]
TURN = 1.0  # degrees per second of heading change (A's velocity, previous scan to next scan) that count as a turn
STARTUP = 2  # a track's first scans are left out: its velocity comes from the broadcast, not yet from the filter
FINAL, WITHIN = 270.0, 20.0  # degrees: runway 27's heading, and how near it a turn must end to count as onto final
CEILING = 6000.0  # feet: the turn statistics only use tracks below this
GAP = 1.5  # a poll more than GAP intervals after the last one follows a gap in the data
SOURCE = "https://api.adsb.lol/v2/point/{}/{}/{}"
# Runway thresholds, from OurAirports runways.csv (public domain), airport EGLL, retrieved 2026-12-19:
# (name, [(latitude, longitude) of the 27 end, (latitude, longitude) of the 09 end]). The 27 end is first because
# a name is drawn at a line's first point and the traffic arrives from the east.
RUNWAYS = [
    ("27L/09R", [(51.464957, -0.434048), (51.46478, -0.486808)]),
    ("27R/09L", [(51.477681, -0.433227), (51.47749, -0.489439)]),
]


def overlays():
    return [{"kind": "runway", "name": name, "points": [list(p) for p in points]} for name, points in RUNWAYS]


def capture(airport=AIRPORT, polls=50, radius=30, interval=5):
    """Poll adsb.lol (the only network access in this file) and return the trimmed capture."""
    origin = AIRPORTS[airport]
    out = []
    # feed() answers an error or a repeated snapshot with an empty stand-in poll. Keep only real responses, so
    # an outage is a gap between two polls (the trackers coast across it) and not a scan with no aircraft.
    for poll in islice(feed(origin, radius, interval), polls * 3 // 2):
        if not poll["ac"]:
            continue
        rows = [
            {k: a[k] for k in KEEP if a.get(k) is not None}
            for a in poll["ac"]
            if a.get("alt_baro") != "ground"
            and a.get("alt_geom") != "ground"
            and a.get("lat") is not None
            and a.get("lon") is not None
        ]
        out.append({"now": poll["now"], "ac": rows})
        print(len(out), poll["now"], len(rows), file=sys.stderr, flush=True)
        if len(out) == polls:
            break
    if len(out) < polls * 3 // 4:
        sys.exit(f"adsb.lol gave only {len(out)} usable polls; nothing saved")
    return {
        "source": f"adsb.lol API v2, GET {SOURCE.format(*origin, radius)}, polled every {interval} s",
        "licence": "adsb.lol data is published under the Open Database Licence (ODbL) 1.0, "
        "https://opendatacommons.org/licenses/odbl/1-0/. Attribution: " + CREDIT + ". This file is a trimmed "
        "derivative of that data.",
        "trimmed_to": list(KEEP),
        "dropped": "Aircraft on the ground and aircraft with no position were dropped, and every field other than "
        "those in trimmed_to. Callsigns are as broadcast.",
        "notes": "Only real responses are kept: nothing was filled in. A poll that was refused (HTTP 429) or failed "
        "shows as a gap longer than the interval between two polls.",
        "airport": airport,
        "origin": list(origin),
        "radius_nm": radius,
        "interval_s": interval,
        "captured_utc": datetime.fromtimestamp(out[0]["now"] / 1000, timezone.utc).isoformat(),
        "polls": out,
    }


class Detector:
    def __init__(self, polls):
        self.polls = polls

    def __iter__(self):
        for poll in self.polls:
            yield datetime.fromtimestamp(poll["now"] / 1000, timezone.utc), poll


class Polled:
    """adsb_live.scans behind the update_tracker(time, detections) interface that monitor's comparison uses."""

    def __init__(self, origin, interval, process_noise, detector=None):
        self.detector = detector
        self._poll = None
        self._scans = scans(self._feed(), origin, interval, process_noise=process_noise)

    def _feed(self):
        while True:
            yield self._poll

    def update_tracker(self, stamp, poll):
        self._poll = poll
        return next(self._scans)


def load(path=DATA):
    return json.loads(Path(path).read_text(encoding="utf8"))


def trackers(data=None):
    data = data or load()
    origin, interval = tuple(data["origin"]), data["interval_s"]
    return (
        Polled(origin, interval, Q_A, Detector(data["polls"])),
        Polled(origin, interval, Q_B),
    )


def packets(data=None, metadata=None):
    a, b = trackers(data)
    return [p for p, _, _ in _frames(a, compare=b, coast=True, metadata=metadata)]


def heading(row):
    return math.degrees(math.atan2(row.mean[1], row.mean[3]))


def analysis(frames, meta):
    """The numbers the story quotes, all read from the decoded frames and their metadata.

    A track-scan is one track in one scan. "Updated" means it had a position in the poll (not coasting). A
    track-scan in a track's first STARTUP scans or on the first scan after a gap is left out of both groups (the gap's effect is counted on its own
    below). A track-scan is "turning" when the heading of A's velocity changes by at least TURN degrees per second from
    the previous to the next scan and the track is below CEILING feet.
    """
    times = [f.time for f in frames]
    labels = [meta["labels"], meta["compare_labels"]]
    # Tracks are matched across A and B by callsign. Both read the same polls, so they have the same tracks.
    ids = []
    for side in (0, 1):
        names = list(labels[side].values())
        ids.append({n: int(i) for i, n in labels[side].items() if names.count(n) == 1})
    shared = sorted(set(ids[0]) & set(ids[1]))
    series = [
        {n: {i: r for i, f in enumerate(frames) for r in f.pair[side].tracks if r.id == ids[side][n]} for n in shared}
        for side in (0, 1)
    ]
    interval = meta["rate_hz"] ** -1
    gaps = [i for i in range(1, len(times)) if times[i] - times[i - 1] > GAP * interval]
    out = {"times": times, "tracks": sorted(shared), "gaps": gaps, "interval": interval}
    kinds = {"turn": [], "straight": []}
    for n in shared:
        index = sorted(series[0][n])
        for j in range(STARTUP, len(index) - 1):
            before, now, after = index[j - 1], index[j], index[j + 1]
            ra, rb = series[0][n][now], series[1][n].get(now)
            if rb is None or ra.flags & 2 or rb.flags & 2 or now in gaps or ra.mean[4] / 0.3048 > CEILING:
                continue
            change = heading(series[0][n][after]) - heading(series[0][n][before])
            rate = abs((change + 180) % 360 - 180) / (times[after] - times[before])
            onto = abs((heading(series[0][n][after]) - FINAL + 180) % 360 - 180) <= WITHIN
            kinds["turn" if rate >= TURN else "straight"].append(
                {"track": n, "frame": now, "rate": rate, "rows": (ra, rb), "sd": [sd(ra), sd(rb)], "final": onto}
            )
    kinds["final"] = [x for x in kinds["turn"] if x["final"]]
    for kind, items in kinds.items():
        out[kind] = {
            "scans": len(items),
            "tracks": len({x["track"] for x in items}),
            "alerts": [sum(x["rows"][s].flags & 1 for x in items) for s in (0, 1)],
            "nis": [float(np.mean([x["rows"][s].nis for x in items])) for s in (0, 1)],
            "sd": [float(np.mean([x["sd"][s] for x in items])) for s in (0, 1)],
            "high": [
                sum(x["rows"][s].nis > chi2.ppf(0.95, x["rows"][s].dof) for x in items) for s in (0, 1)
            ],
            "items": items,
        }
    # The sharpest turn onto final: the track-scan where A's NIS is highest.
    out["peak"] = max(kinds["final"], key=lambda x: x["rows"][0].nis)
    out["peak_a"], out["peak_b"] = (int(i) for i in (ids[0][out["peak"]["track"]], ids[1][out["peak"]["track"]]))
    # Coasting: tracks with no position in a poll are predicted forward.
    coasting = [[sum(1 for r in f.pair[s].tracks if r.flags & 2) for f in frames] for s in (0, 1)]
    out["coasting"] = {
        "scans": coasting[0],
        "total": sum(coasting[0]),
        "same": coasting[0] == coasting[1],
        "most": max(range(len(frames)), key=lambda i: (coasting[0][i], -i)),
    }
    out["max_tracks"] = max(len(f.pair[0].tracks) for f in frames)
    # The first scan after each gap: every track was predicted across the whole gap.
    out["after_gap"] = []
    for i in gaps:
        rows = [[r for r in frames[i].pair[s].tracks if not r.flags & 2] for s in (0, 1)]
        out["after_gap"].append(
            {
                "frame": i,
                "seconds": times[i] - times[i - 1],
                "updated": len(rows[0]),
                "alerts": [sum(r.flags & 1 for r in rows[s]) for s in (0, 1)],
                "nis": [float(np.mean([r.nis for r in rows[s]])) for s in (0, 1)],
                "high": [sum(r.nis > chi2.ppf(0.95, r.dof) for r in rows[s]) for s in (0, 1)],
            }
        )
    # The same statistics over every scan not just after a gap, for comparison.
    ordinary = [
        r.nis
        for i, f in enumerate(frames)
        if i not in gaps and i > 0
        for r in f.pair[0].tracks
        if not r.flags & 2
    ]
    out["ordinary_nis"] = float(np.mean(ordinary))
    out["alerts"] = [sum(1 for f in frames for r in f.pair[s].tracks if r.flags & 1) for s in (0, 1)]
    out["track_scans"] = sum(len(f.pair[0].tracks) for f in frames)
    # What the fewer alerts cost: the mean position uncertainty of every track-scan, with and without a new position.
    out["uncertainty"] = {
        kind: [
            float(np.mean([sd(r) for f in frames for r in f.pair[s].tracks if bool(r.flags & 2) == blind]))
            for s in (0, 1)
        ]
        for kind, blind in (("updated", False), ("coasting", True))
    }
    return out


def sd(row):
    """One standard deviation of position (metres) in the horizontal plane."""
    return float(np.sqrt((row.cov[0] + row.cov[3]) / 2))


def story(frames, meta):
    info = analysis(frames, meta)
    t = info["times"]
    turn, final, straight, peak = info["turn"], info["final"], info["straight"], info["peak"]
    ra, rb = peak["rows"]
    gap = info["after_gap"][0]
    most = info["coasting"]["most"]
    updated = len(frames[gap["frame"]].pair[0].tracks)
    limit = chi2.ppf(0.95, ra.dof)
    sure, blind = info["uncertainty"]["updated"], info["uncertainty"]["coasting"]
    captions = [
        {
            "time": 0.0,
            "text": (
                f"Real data: {len(frames)} polls of adsb.lol (ODbL) around Heathrow, {t[-1] / 60:.1f} min from "
                f"{meta['captured_utc'][11:16]} UTC on 19 Dec 2026, {len(info['tracks'])} aircraft, runways 27L and 27R "
                "drawn. Both trackers read the same polls. There is no truth, so only NIS, alerts and coasting show."
            ),
        },
        {
            "time": t[gap["frame"]],
            "tracker": "a",
            "text": (
                f"This poll came {gap['seconds']:g} s after the last (usually {info['interval']:g} s), so every track was predicted across the gap. Here "
                f"A has {gap['alerts'][0]} alerting of {gap['updated']} updated tracks (mean NIS {gap['nis'][0]:.1f}) and "
                f"B {gap['alerts'][1]} alerting (mean NIS {gap['nis'][1]:.1f}). A's mean NIS on other scans is {info['ordinary_nis']:.1f}."
            ),
        },
        {
            "time": t[peak["frame"]],
            "tracker": "a",
            "track": info["peak_a"],
            "text": (
                f"{peak['track']} turns onto the runway 27 approach at {peak['rate']:.1f} degrees per second, "
                f"{ra.mean[4] / 0.3048:.0f} ft. A expects a straight line: NIS {ra.nis:.0f} against a 95% limit of "
                f"{limit:.1f}, and its ANIS alert is {'on' if ra.flags & 1 else 'off'}."
            ),
        },
        {
            "time": t[peak["frame"]],
            "tracker": "b",
            "track": info["peak_b"],
            "text": (
                f"The same scan on B: NIS {rb.nis:.1f}. B allows for more change of velocity between polls, so the same turn "
                f"scores inside the limit, with a position uncertainty of {sd(rb):.0f} m against A's {sd(ra):.0f} m. "
                f"Its ANIS alert is {'on' if rb.flags & 1 else 'off'}."
            ),
        },
        {
            "time": t[most],
            "tracker": "a",
            "text": (
                f"Coasting: {info['coasting']['scans'][most]} of {len(frames[most].pair[0].tracks)} tracks have no new "
                "position in this poll, so each is predicted forward and carries no new NIS. "
                f"{info['coasting']['total']} track-scans coast over the recording, the same ones for A and B."
            ),
        },
        {
            "time": t[-3],
            "tracker": "a",
            "text": (
                f"Turning at {TURN:g} degree per second or more below {CEILING:.0f} ft, A alerts on {turn['alerts'][0]} of "
                f"{turn['scans']} track-scans (mean NIS {turn['nis'][0]:.0f}), B on {turn['alerts'][1]} ({turn['nis'][1]:.1f}). "
                f"Onto runway 27 final: A {final['alerts'][0]} of {final['scans']} (NIS {final['nis'][0]:.0f}), "
                f"B {final['alerts'][1]} ({final['nis'][1]:.1f})."
            ),
        },
        {
            "time": t[-2],
            "tracker": "b",
            "text": (
                f"B is not only turn-tolerant. In straight flight its mean NIS falls from {straight['nis'][0]:.1f} to "
                f"{straight['nis'][1]:.1f} (about 3 is right) and its alerts from {straight['alerts'][0]} of "
                f"{straight['scans']} to {straight['alerts'][1]}, with {straight['sd'][1] / straight['sd'][0]:.1f} times the "
                "position uncertainty. A looser filter also hides errors."
            ),
        },
        {
            "time": t[-1],
            "tracker": "b",
            "text": (
                f"The trade-off: A alerts {info['alerts'][0]} times and B {info['alerts'][1]}, but B is less sure where each aircraft "
                f"is. Its average position uncertainty (one standard deviation) is {sure[1]:.0f} m, not {sure[0]:.0f} m, and "
                f"{blind[1]:.0f} m, not {blind[0]:.0f} m, with no new position. No faults are labelled here, so fewer alerts do not prove B right."
            ),
        },
    ]
    return {
        "title": "Real aircraft near Heathrow",
        "question": (
            "Real ADS-B positions, no truth. When aircraft turn, does a tracker built for straight flight "
            "notice, and what does a looser one cost?"
        ),
        "captions": sorted(captions, key=lambda c: c["time"]),
    }


def build_recording():
    """Return the bytes of examples/approach.ssr."""
    data = load()
    info = {}
    raw = packets(data, info)
    frames = [decode_message(p) for p in raw]
    airport = {"lat": data["origin"][0], "lon": data["origin"][1], "name": data["airport"]}
    info.update(
        format_version=2,
        scenario=f"ADS-B {data['airport']} approach: {NAMES[0]} vs {NAMES[1]}",
        filters=NAMES,
        comparison="trackers",
        attribution=CREDIT,
        rate_hz=1 / data["interval_s"],
        frame_count=len(raw),
        origin=airport,
        captured_utc=data["captured_utc"],
    )
    return pack_recording(raw, info, story=story(frames, info), overlays=overlays())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--record", action="store_true", help="rebuild approach.ssr from the committed capture")
    group.add_argument("--capture", action="store_true", help="poll adsb.lol and replace the committed capture")
    args = parser.parse_args()
    if args.capture:
        DATA.write_text(json.dumps(capture(), separators=(",", ":")), encoding="utf8")
    elif args.record:
        Path(__file__).with_name("approach.ssr").write_bytes(build_recording())
    else:
        from stonesoup_webgpu import monitor

        meta = {}
        data = load()
        frames = [decode_message(p) for p in packets(data, meta)]
        a, b = trackers(data)
        monitor(
            a, compare=b, name=NAMES[0], compare_name=NAMES[1], rate_hz=1 / data["interval_s"], attribution=CREDIT,
            origin=(data["origin"][0], data["origin"][1], data["airport"]), overlays=overlays(), story=story(frames, meta),
        )
