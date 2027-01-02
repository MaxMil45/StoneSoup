"""Write docs/gallery.md: guided links into the sample recordings, with numbers computed from them.

Every quoted value comes from the recordings in examples/ through the Python reader, so the page cannot drift
from the data. tests/test_gallery.py regenerates it and fails when the committed page differs.
Run `python scripts/make_gallery.py` after changing a recording.
"""

import re
import sys
from functools import cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))

import approach  # noqa: E402
import crossing  # noqa: E402
import dropout  # noqa: E402
import harbour  # noqa: E402
import latency  # noqa: E402
import manoeuvre  # noqa: E402

from stonesoup_webgpu.detections import NONE  # noqa: E402
from stonesoup_webgpu.reader import open_session  # noqa: E402

GOSPA_HIGH = 40.0  # metres: "high" in the crossing, with a 30 m cut-off
GOSPA_LOW = 20.0
PAGE = ROOT / "docs" / "gallery.md"


@cache
def recording(name):
    return open_session((ROOT / "examples" / name).read_bytes())[0]


def sides(frame):
    """Rows and scene per tracker: A and B for two trackers, EKF and UKF for the legacy pair."""
    if frame.pair:
        return [(s.tracks, s.scene) for s in frame.pair]
    return [(frame.ekf, None), (frame.sigma, None)]


def alerts(rows):
    return sum(1 for r in rows if r.flags & 1)


def mean_nees(rows):
    values = [r.nees for r in rows if not np.isnan(r.nees)]
    return float(np.mean(values)) if values else float("nan")


def tracks(n):
    return f"{n} alerting track" + ("" if n == 1 else "s")


def clock(frame):
    return f"{frame.time:.2f} s"


def link(name, index, frames, tracker, label=None, named=True):
    text = label or f"{clock(frames[index])} (frame {index})"
    text += f", tracker {tracker.upper()}" if named else ""
    return f"[{text}](../?recording=samples/{name}&frame={index}&tracker={tracker})"


def turn():
    frames = recording("turn.ssr")
    for f in frames:
        (a, _), (b, _) = sides(f)
        assert alerts(a) == alerts(b) and np.isclose(mean_nees(a), mean_nees(b), equal_nan=True)
    peak = max(range(len(frames)), key=lambda i: mean_nees(frames[i].ekf))
    f = frames[peak]
    return f"""## 1. A linear model and an unmodelled turn

`turn.ssr` has {len(frames)} frames of 25 tracks. On this linear model the EKF and the UKF report the same alert count and mean NEES at every frame. The mean NEES peaks at {mean_nees(f.ekf):.2f} at {clock(f)}, with {tracks(alerts(f.ekf))} on ANIS, in both filters: a large position error need not trigger the innovation alert.

- {link("turn.ssr", peak, frames, "a", "Peak mean NEES, " + clock(f) + f" (frame {peak})")} and {link("turn.ssr", peak, frames, "b", "the same frame")}
"""


def radar():
    frames = recording("radar.ssr")
    gap = max(range(len(frames)), key=lambda i: abs(alerts(frames[i].ekf) - alerts(frames[i].sigma)))
    picks = [gap, 200, len(frames) - 1]
    lines = []
    for i in picks:
        f = frames[i]
        lines.append(
            f"- {link('radar.ssr', i, frames, 'a', clock(f) + f' (frame {i})')}: EKF mean NEES {mean_nees(f.ekf):.2f} with "
            f"{tracks(alerts(f.ekf))}; {link('radar.ssr', i, frames, 'b', 'UKF')} {mean_nees(f.sigma):.2f} with {alerts(f.sigma)}."
        )
    return (
        """## 2. Radar convergence: EKF against UKF

`radar.ssr` tracks 25 targets from one radar at (2200, 400, 0) m with a bearing, elevation and range model. The filters start apart and approach each other. Link text names the EKF; the UKF link opens the same frame on the other filter.

"""
        + "\n".join(lines)
        + "\n"
    )


def compare():
    frames = recording("compare.ssr")
    gap = max(range(len(frames)), key=lambda i: abs(alerts(sides(frames[i])[0][0]) - alerts(sides(frames[i])[1][0])))
    f = frames[gap]
    (a, _), (b, _) = sides(f)
    return f"""## 3. Two trackers on one detector

`compare.ssr` runs a nominal tracker and a second with much larger process noise (`examples/compare_trackers.py`) on the same {len(frames)} scans. The second inflates its uncertainty, which lowers NEES and its alert count. They differ most in alerts at {clock(f)} (frame {gap}): nominal {tracks(alerts(a))} with mean NEES {mean_nees(a):.2f}, high-Q {alerts(b)} with {mean_nees(b):.2f}.

- {link("compare.ssr", gap, frames, "a", "Nominal at " + clock(f) + f" (frame {gap})")}
- {link("compare.ssr", gap, frames, "b", "High Q at the same frame")}
"""


def stats(frame, side):
    rows, scene = sides(frame)[side]
    used = int(np.count_nonzero(frame.detections.links[side] != NONE))
    return (
        f"GOSPA {scene.gospa:.1f} m, {scene.missed} missed, {scene.false} false, {scene.switches} ID switches, "
        f"{alerts(rows)} alerting, {used} of {len(frame.detections.points)} detections used"
    )


def crossing_events(frames):
    events = []
    first_miss = next(i for i, f in enumerate(frames) if i >= 2 and sides(f)[0][1].missed)
    events.append((first_miss, "a", "The detector first misses truth 1 (the run lasts four scans)"))
    for side, tracker in enumerate("ab"):
        switch = next((i for i, f in enumerate(frames) if sides(f)[side][1].switches), None)
        if switch is not None:
            events.append((switch, tracker, "ID switch: a truth is now followed by a different track"))
        high = [
            i
            for i, f in enumerate(frames)
            if i >= 2 and sides(f)[side][1].gospa >= GOSPA_HIGH and not alerts(sides(f)[side][0])
        ]
        low = [
            i
            for i, f in enumerate(frames)
            if i >= 2 and sides(f)[side][1].gospa <= GOSPA_LOW and alerts(sides(f)[side][0])
        ]
        events += [(i, tracker, f"GOSPA at least {GOSPA_HIGH:g} m and no alert") for i in high[:2]]
        events += [(i, tracker, f"Alert while GOSPA is at most {GOSPA_LOW:g} m") for i in low[:2]]
    return sorted(events)


def closest_approach():
    paths, _ = crossing.scenario()
    pairs = zip(paths[0].states, paths[1].states)
    seconds, gap = min(
        (
            (i * crossing.STEP, float(np.hypot(*(np.ravel(a.state_vector)[[0, 2]] - np.ravel(b.state_vector)[[0, 2]]))))
            for i, (a, b) in enumerate(pairs)
        ),
        key=lambda item: item[1],
    )
    return seconds, gap


def crossing_section():
    frames = recording("crossing.ssr")
    seconds, gap = closest_approach()
    items = []
    for i, tracker, text in crossing_events(frames):
        items.append(f"- {link('crossing.ssr', i, frames, tracker)}: {text}. {stats(frames[i], 'ab'.index(tracker))}.")
    return (
        f"""## 4. A seeded crossing: step through the associations

`crossing.ssr` ({len(frames)} scans at 0.5 s, from `examples/crossing.py`, seed {crossing.SEED}) has two targets that pass {gap:.0f} m apart at {seconds:g} s, two clutter points per scan, and truth 1 undetected for four scans. Tracker A uses a wide gate and tracker B a tight gate with more process noise, so they use different detections. GOSPA uses a {crossing.GATE:g} m cut-off.

Open a link and use the left and right arrow keys to step. The detections are shown from the start, and the **Detections** button hides them: a green diamond with a line to a track marks a detection that tracker used, and an orange X a detection it did not use (an unused detection is not necessarily clutter). **Wide gate** and **Tight gate** in the inspector switch the tracker. GOSPA looks at positions against truth and the alert flag at innovation statistics, so they can disagree, and the list below picks frames where they do.

"""
        + "\n".join(items)
        + "\n"
    )


def manoeuvre_section():
    frames = recording("manoeuvre.ssr")
    info = manoeuvre.analysis(frames)
    a, b = info["a"], info["b"]
    start, first = info["start"], info["first"]
    sa, sb = info["sums"][0][first], info["sums"][1][first]
    peak = max(range(start, len(frames)), key=lambda i: info["sums"][0][i][2] if info["sums"][0][i][1] else 0)
    return f"""## 5. A turn the model does not expect

`manoeuvre.ssr` ({len(frames)} scans at {manoeuvre.STEP:g} s, from `examples/manoeuvre.py`, seed {manoeuvre.SEED}) has {info["tracks"]} targets that fly straight at {manoeuvre.SPEED:g} m/s, turn left at {manoeuvre.TURN_RATE:g} degrees per second from {manoeuvre.TURN_START:g} s to {manoeuvre.TURN_END:g} s, then fly straight again. Both trackers read the same detections. Tracker A ("Constant velocity") assumes targets keep their velocity (acceleration noise {manoeuvre.Q_A:g}). Tracker B ("Turn-aware") is the same filter with acceleration noise {manoeuvre.Q_B:g}, so it allows for a change of velocity. It is not an IMM or a constant-turn filter, which the viewer's one-Gaussian track format cannot carry.

Between {manoeuvre.TURN_START:g} s and {manoeuvre.TURN_END:g} s tracker A has {a["alerts"]} alerting track-scans and tracker B {b["alerts"]}. The mean NEES over those scans is {a["mean_nees"]:.0f} for A and {b["mean_nees"]:.1f} for B, and it is inside the 95% interval for the scan's track count in {a["in_bounds"]} of {a["scored_frames"]} scans for A and {b["in_bounds"]} of {b["scored_frames"]} for B. A first alerts at {frames[first].time:g} s ({sa[0]} of {sa[1]} tracks, mean NEES {sa[2]:.0f} against an upper bound of {sa[4]:.1f}); B at that scan has {sb[0]} alerting and mean NEES {sb[2]:.1f}. A's last alert is at {frames[info["last"]].time:g} s.

- {link("manoeuvre.ssr", start, frames, "a", "Turn starts, " + clock(frames[start]) + f" (frame {start})")}
- {link("manoeuvre.ssr", first, frames, "a", "A's first alert, " + clock(frames[first]) + f" (frame {first})")} and {link("manoeuvre.ssr", first, frames, "b", "the same scan")}
- {link("manoeuvre.ssr", peak, frames, "a", "A's highest mean NEES, " + clock(frames[peak]) + f" (frame {peak})")} and {link("manoeuvre.ssr", peak, frames, "b", "the same scan")}
"""


def latency_section():
    frames = recording("latency.ssr")
    info = latency.analysis(frames)
    a, b = info["a"], info["b"]
    start, first, peak = info["start"], info["first"], info["peak"]
    scan = latency.phases()["straight"][0][-1]
    pa, pb = info["sums"][0][peak], info["sums"][1][peak]
    return f"""## 6. Find the bug: late timestamps

`latency.ssr` ({len(frames)} scans about {latency.STEP:g} s apart, from `examples/latency.py`, seed {latency.SEED}) has {info["tracks"]} targets that fly straight at {latency.SLOW:g} m/s, speed up to {latency.FAST:g} m/s over 30 s while turning left at {latency.TURN_RATE:g} degree per second, slow down while turning back, and fly straight again. The sensor delivers each scan {latency.DELAY * 1000:.0f} ms after it measured it, give or take up to {latency.JITTER * 1000:.0f} ms. Both trackers are the same filter (acceleration noise {latency.Q:g}) on the same detections. Tracker A ("Arrival time (bug)") stamps each scan with its arrival time. Tracker B ("Measurement time (fixed)") updates at the time the scan was measured and reports its tracks at the arrival time. Truth is compared at the arrival time.

On the straight legs (after the first {latency.STARTUP:g} s) neither tracker raises an alert, and their mean position errors are {a["straight"]["error"]:.1f} m for A and {b["straight"]["error"]:.1f} m for B, {info["gap"]:.1f} m apart. In the delay's {latency.DELAY:g} s a target at {latency.SLOW:g} m/s moves {info["lag"]:g} m. While the targets manoeuvre ({latency.LEGS[0]:g} s to {latency.LEGS[2]:g} s) A has {a["manoeuvre"]["alerts"]} alerting track-scans and B {b["manoeuvre"]["alerts"]}, over the whole recording {a["alerts"]} and {b["alerts"]}. The mean position error is {a["manoeuvre"]["error"]:.1f} m for A and {b["manoeuvre"]["error"]:.1f} m for B, and the mean NEES {a["manoeuvre"]["nees"]:.0f} and {b["manoeuvre"]["nees"]:.0f}. The picture is {info["extent"] / 1000:.0f} km across, so A's worst scan-mean error of {a["manoeuvre"]["worst"]:.0f} m is under 1% of it. A first alerts at {frames[first].time:.1f} s.

A delay of exactly {latency.DELAY * 1000:.0f} ms on every scan would not make A alert: A would be tracking the true path shifted in time, which is as predictable as the true path, so its NIS would match B's and only its distance from truth would show it. The timing jitter is what makes A's measurements disagree with its predictions, and the disagreement grows with speed. `tests/test_latency.py` checks both.

- {link("latency.ssr", scan, frames, "a", "Straight leg, " + clock(frames[scan]) + f" (frame {scan})")} and {link("latency.ssr", scan, frames, "b", "the same scan")}
- {link("latency.ssr", start, frames, "a", "Speed-up starts, " + clock(frames[start]) + f" (frame {start})")}
- {link("latency.ssr", first, frames, "a", "A's first alert, " + clock(frames[first]) + f" (frame {first})")} and {link("latency.ssr", first, frames, "b", "the same scan")}
- {link("latency.ssr", peak, frames, "a", "A's largest mean error, " + clock(frames[peak]) + f" (frame {peak}, {pa['error']:.0f} m against B's {pb['error']:.0f} m)")} and {link("latency.ssr", peak, frames, "b", "the same scan")}
"""


def dropout_section():
    frames = recording("dropout.ssr")
    info = dropout.analysis(frames)
    one, two = info["vehicles"]
    a, b = one["a"], one["b"]
    early, mid, end = b["gap"][3], b["mid"], b["end"]
    enter = dropout.index(one["enter"])
    gone, new = dropout.index(a["gone"]), a["new"]
    return f"""## 7. GPS dropout: predicting blind

`dropout.ssr` ({len(frames)} scans {dropout.STEP:g} s apart, from `examples/dropout.py`, seed {dropout.SEED}) has {len(dropout.OFFSETS)} vehicles that drive at {dropout.SPEED:g} m/s along a road drawn as an overlay, the second {dropout.OFFSETS[1]:g} s behind the first. A GNSS-like sensor reports each position with {dropout.NOISE:g} m noise on each axis. A tunnel covers {dropout.TUNNEL:g} m of the road, so a vehicle inside it is not detected for {dropout.GAP:g} s, and the road runs straight for {dropout.STRAIGHT:g} m, turns left through 90 degrees (radius {dropout.RADIUS:g} m) and runs straight again inside it. Both trackers are the same filter (constant velocity, acceleration noise {dropout.Q:g}) on the same detections, and they differ only in when they delete a track: tracker A ("{dropout.NAMES[0]}") after {dropout.DELETE_A:g} s without a detection and tracker B ("{dropout.NAMES[1]}") after {dropout.DELETE_B:g} s.

Over the recording A has {info["switches"][0]} ID switches and B {info["switches"][1]}. A deletes the first vehicle's track at {a["gone"]:g} s and starts a new one, T-{a["after"]:02d}, at {frames[new].time:g} s after 3 detections, where B keeps T-{b["before"]:02d}. B's position uncertainty (one standard deviation) grows on every one of the {len(b["gap"])} scans of the gap, from {b["start"]["sd"]:.1f} m to {end["sd"]:.0f} m, and is {b["back"]["sd"]:.1f} m on the scan with a detection again. The turn moves the vehicle off B's straight-line prediction by up to {b["farthest"]["error"]:.0f} m, and the truth stays inside B's 95% ellipse on every scan of the gap (worst {b["worst"]["mahalanobis"]:.1f} against a limit of {info["chi"]:.2f}). The second vehicle does the same {dropout.OFFSETS[1]:g} s later: A switches to T-{two["a"]["after"]:02d}, and B keeps T-{two["b"]["before"]:02d}. `tests/test_dropout.py` checks each of these numbers.

- {link("dropout.ssr", enter, frames, "b", "Entering the tunnel, " + clock(frames[enter]) + f" (frame {enter})")} and {link("dropout.ssr", enter, frames, "a", "the same scan")}
- {link("dropout.ssr", early["frame"], frames, "b", "B coasting, " + clock(frames[early["frame"]]) + f" (frame {early['frame']}, uncertainty {early['sd']:.1f} m)")}
- {link("dropout.ssr", gone, frames, "a", "A's track is gone, " + clock(frames[gone]) + f" (frame {gone})")} and {link("dropout.ssr", gone, frames, "b", "the same scan")}
- {link("dropout.ssr", mid["frame"], frames, "b", "Mid-turn, " + clock(frames[mid["frame"]]) + f" (frame {mid['frame']}, error {mid['error']:.0f} m)")}
- {link("dropout.ssr", end["frame"], frames, "b", "End of the gap, " + clock(frames[end["frame"]]) + f" (frame {end['frame']}, uncertainty {end['sd']:.0f} m)")}
- {link("dropout.ssr", new, frames, "a", "A's new track, " + clock(frames[new]) + f" (frame {new})")} and {link("dropout.ssr", new, frames, "b", "the same scan")}
"""


def approach_section():
    frames = recording("approach.ssr")
    meta = open_session((ROOT / "examples" / "approach.ssr").read_bytes())[1]
    info = approach.analysis(frames, meta)
    turn, final, straight, peak = info["turn"], info["final"], info["straight"], info["peak"]
    ra, rb = peak["rows"]
    gaps, most = info["after_gap"], info["coasting"]["most"]
    first = gaps[0]["frame"]
    coasting = f"{info['coasting']['scans'][most]} of {len(frames[most].pair[0].tracks)}"
    return f"""## 8. Real aircraft near Heathrow

`approach.ssr` ({len(frames)} polls, from `examples/approach.py`) is real data: {len(info["tracks"])} aircraft within 30 nautical miles of Heathrow, polled every {info["interval"]:g} s from {meta["captured_utc"][11:16]} UTC on 19 December 2026 ({frames[-1].time / 60:.1f} minutes, in a westerly wind, so arrivals line up with runways 27L and 27R). Data: adsb.lol (ODbL). The viewer shows that credit as the recording's attribution, and the trimmed polls it was built from are committed as `examples/data/approach_capture.json` with the licence note. Callsigns are as broadcast. Runways are drawn from OurAirports thresholds (public domain). There is no truth, so the numbers below are NIS, alerts and coasting only.

Both trackers read the same polls. Tracker A ("{approach.NAMES[0]}") is `examples/adsb_live.py` as it is, with acceleration noise {approach.Q_A[0]:g} east and north. Tracker B ("{approach.NAMES[1]}") raises the horizontal noise to {approach.Q_B[0]:g}, enough for about 19 m/s of velocity change over a poll (a 3 degree-per-second turn at approach speed). It is not an IMM or a constant-turn filter.

Track-scans below {approach.CEILING:.0f} ft turning at {approach.TURN:g} degree per second or more (by the heading of A's velocity): there are {turn["scans"]} of them on {turn["tracks"]} aircraft. A alerts on {turn["alerts"][0]} of them and B on {turn["alerts"][1]}, and the mean NIS is {turn["nis"][0]:.1f} for A and {turn["nis"][1]:.1f} for B. Where the turn ends within {approach.WITHIN:g} degrees of runway 27's heading ({final["scans"]} track-scans on {final["tracks"]} aircraft): A alerts on {final["alerts"][0]}, B on {final["alerts"][1]}, mean NIS {final["nis"][0]:.1f} and {final["nis"][1]:.1f}. That is a small sample. So B changes the NIS in turns a lot and the ANIS alert count less.

B is not specific to turns. In straight flight ({straight["scans"]} track-scans) A's mean NIS is {straight["nis"][0]:.1f} and B's {straight["nis"][1]:.1f} (about 3 would be right for a 3-D filter), A alerts on {straight["alerts"][0]} and B on {straight["alerts"][1]}, and B's position uncertainty is {straight["sd"][1] / straight["sd"][0]:.1f} times A's. A also alerts on {100 * straight["alerts"][0] / straight["scans"]:.0f}% of straight track-scans, so an alert here does not always mean a turn. The feed has {len(gaps)} gaps of {gaps[0]["seconds"]:.0f} s (every other poll is {info["interval"]:g} s apart): on the first scan after each, A alerts on {gaps[0]["alerts"][0]} and {gaps[1]["alerts"][0]} tracks and B on {gaps[0]["alerts"][1]} and {gaps[1]["alerts"][1]}. Over the recording {info["coasting"]["total"]} track-scans coast (an aircraft with no new position in a poll), the same ones for both trackers.

**The trade-off.** From A to B the alerts fall from {info["alerts"][0]} to {info["alerts"][1]} of {info["track_scans"]:,} track-scans, but the tracker is less sure where each aircraft is. Its average position uncertainty (one standard deviation, level with the ground) grows from {info["uncertainty"]["updated"][0]:.0f} m to {info["uncertainty"]["updated"][1]:.0f} m in scans with a new position, and from {info["uncertainty"]["coasting"][0]:.0f} m to {info["uncertainty"]["coasting"][1]:.0f} m in scans without one. Nobody has labelled faults in this recording, so fewer alerts do not prove that B's setting is right. `tests/test_approach.py` checks each of these numbers.

- {link("approach.ssr", first, frames, "a", "First scan after a gap, " + clock(frames[first]) + f" (frame {first})")} and {link("approach.ssr", first, frames, "b", "the same scan")}
- {link("approach.ssr", peak["frame"], frames, "a", f"{peak['track']} turning onto runway 27, " + clock(frames[peak["frame"]]) + f" (frame {peak['frame']}, NIS {ra.nis:.0f})")} and {link("approach.ssr", peak["frame"], frames, "b", f"the same scan (NIS {rb.nis:.1f})")}
- {link("approach.ssr", most, frames, "a", "Most tracks coasting, " + clock(frames[most]) + f" (frame {most}, {coasting})")}

To record again, run `python examples/approach.py --capture` once (it polls adsb.lol every 5 s for about four minutes and keeps the default interval, because the API rate limits; do not loop it), check the new capture in `examples/data/`, then `python examples/approach.py --record` and `python scripts/make_gallery.py`. Rewrite the tests' numbers and the Samples text from the new capture. The numbers on this page come from the capture committed with the file, not from a live feed.
"""


def harbour_section():
    frames = recording("harbour.ssr")
    meta = open_session((ROOT / "examples" / "harbour.ssr").read_bytes())[1]
    info = harbour.analysis(frames, meta)
    change, steady, stopped, stops = info["change"], info["steady"], info["stopped"], info["stops"]
    ships, silent, peak, gap = info["ships"], info["silent"], info["peak"], info["after_gap"]
    most, coast = info["coasting"]["most"], info["coasting"]
    ra, rb = peak["rows"]
    near = harbour.alignment()
    return f"""## 9. Real ships in New York harbour

`harbour.ssr` ({len(frames)} scans {info["interval"]:g} s apart, from `examples/harbour.py`) is real data: {info["reports"]:,} AIS position reports from {ships["all"]} ships in the Upper Bay of New York and New Jersey, from {harbour.START:%H:%M} to {harbour.END:%H:%M} UTC on {harbour.START:%A} {harbour.START.day} September {harbour.START.year}. Data: NOAA and BOEM MarineCadastre AIS (public domain). The reports in the viewer's box are committed as `examples/data/harbour_ais.csv` with the source and licence note, and the shoreline drawn under them as `examples/data/harbour_coast.json`, simplified from the US Census Bureau's TIGER/Line water polygons (public domain). Names and MMSI numbers are as broadcast. There is no truth, so the numbers below are NIS, alerts and coasting only, and a ship's own broadcast speed and course describe what it was doing between two reports.

Both trackers are the same constant-velocity filter on the same reports (a ship's MMSI says which track a report belongs to, so there is no association step), and they differ only in process noise. Tracker A ("{harbour.NAMES[0]}") has q = {harbour.Q_A:g}, a nearly steady path as for a cruising aircraft: it allows about {(harbour.Q_A * 60) ** 0.5:.1f} m/s of velocity change over a 60 s gap. Tracker B ("{harbour.NAMES[1]}") has q = {harbour.Q_B:g}, about {(harbour.Q_B * 60) ** 0.5:.1f} m/s over 60 s, a harbour speed, so a tug or ferry can stop or turn between two reports. {ships["stopped"]} ships sent under {harbour.STOPPED:g} knot in every report and {ships["moving"]} passed {harbour.MOVING:g} knots, {ships["changed"]} of them also stopped. The median gap between a ship's reports is {info["report_gap"]["median"]:.0f} s (the longest {info["report_gap"]["longest"] / 60:.0f} min), so {coast["total"]} of {info["track_scans"]} track-scans ({100 * coast["total"] / info["track_scans"]:.0f}%) coast, the same ones for both.

Between two reports of one ship: when it changed speed or course ({change["scans"]} track-scans on {change["tracks"]} ships) A alerts on {change["alerts"][0]} and B on {change["alerts"][1]}, and the mean NIS is {change["nis"][0]:.1f} for A and {change["nis"][1]:.1f} for B (2 degrees of freedom, so about 2 is consistent). The {stops["scans"]} of those where a ship stopped or got under way give A {stops["alerts"][0]} alerts (mean NIS {stops["nis"][0]:.1f}) and B {stops["alerts"][1]} ({stops["nis"][1]:.1f}). Stopped ships ({stopped["scans"]} track-scans): A alerts on {stopped["alerts"][0]} and B on {stopped["alerts"][1]}. {silent["scans"]} ships that were under way sent nothing for at least {harbour.LONG_GAP / 60:g} min and then reported: A alerts on {silent["alerts"][0]}, B on {silent["alerts"][1]}.

B is not specific to stops and turns. On ships that kept a steady speed ({steady["scans"]} track-scans) A's mean NIS is {steady["nis"][0]:.1f} and B's {steady["nis"][1]:.2f}, and B's position uncertainty is {steady["sd"][1] / steady["sd"][0]:.1f} times A's (about {steady["sd"][1]:.0f} m against {steady["sd"][0]:.0f} m), so B would also hide a real error. The shoreline lines up with the ships: {100 * near["stopped_near"]:.0f}% of the {near["stopped"]} ships that never moved lie within 100 m of a drawn shoreline, and only {near["fast_close"]} of {near["fast"]} reports at 5 knots or more are within 10 m of one. `tests/test_harbour.py` checks each of these numbers.

- {link("harbour.ssr", peak["frame"], frames, "a", f"{peak['name']} stops, " + clock(frames[peak["frame"]]) + f" (frame {peak['frame']}, NIS {ra.nis:.0f})")} and {link("harbour.ssr", peak["frame"], frames, "b", f"the same scan (NIS {rb.nis:.1f})")}
- {link("harbour.ssr", gap["frame"], frames, "a", f"{gap['name']} after {gap['gap'] / 60:.1f} min of silence, " + clock(frames[gap["frame"]]) + f" (frame {gap['frame']}, NIS {gap['rows'][0].nis:.0f})")} and {link("harbour.ssr", gap["frame"], frames, "b", f"the same scan (NIS {gap['rows'][1].nis:.1f})")}
- {link("harbour.ssr", most, frames, "a", "Most tracks coasting, " + clock(frames[most]) + f" (frame {most}, {coast['scans'][most]} of {len(frames[most].pair[0].tracks)})")}

To cut the extract again, download the day's file from `https://coast.noaa.gov/htdata/CMSP/AISDataHandler/2024/AIS_2024_09_11.zip` (363 MB, not committed) and run `python scripts/make_ais.py AIS_2024_09_11.zip`, adding `--shoreline` and the eight county zips named in the script to redraw the coast. Then run `python examples/harbour.py --record` and `python scripts/make_gallery.py`, and rewrite the tests' numbers and the Samples text. To use another harbour or time, change `BOX` and `START` in the script, and `ORIGIN` in `examples/harbour.py`. The numbers on this page come from the committed extract, not from the download.
"""


def start_here():
    turning, late, real = recording("manoeuvre.ssr"), recording("latency.ssr"), recording("approach.ssr")
    surprised = manoeuvre.analysis(turning)["first"]
    stamped = latency.analysis(late)["first"]
    peak = approach.analysis(real, open_session((ROOT / "examples" / "approach.ssr").read_bytes())[1])["peak"]
    return f"""- {link("manoeuvre.ssr", surprised, turning, "a", "A target turns and the tracker expects it to go straight", named=False)}: the moment of its first alert.
- {link("latency.ssr", stamped, late, "a", "A bug in the timestamps", named=False)}: every scan is stamped a little late, and the alert finds it.
- {link("approach.ssr", peak["frame"], real, "a", "A real aircraft turning towards Heathrow", named=False)}: the largest surprise in the recording's turns."""


def contents(sections):
    """One line per section, with the address that GitHub and the published page both give its heading."""
    lines = []
    for text in sections:
        number, title = re.match(r"## (\d+)\. (.+)", text).groups()
        slug = re.sub(r"[^\w\s-]", "", title.lower()).replace(" ", "-")
        lines.append(f"{number}. [{title}](#{number}-{slug})")
    return "\n".join(lines)


def page():
    sections = [
        turn(),
        radar(),
        compare(),
        crossing_section(),
        manoeuvre_section(),
        latency_section(),
        dropout_section(),
        approach_section(),
        harbour_section(),
    ]
    body = "\n".join(sections)
    return f"""# Guided examples

Each link opens the viewer at one moment of a sample recording. An alert means that a track's measurements keep landing further out than its tracker says they should (ANIS above its limit). NEES compares the claimed uncertainty with the true error, where the truth is known.

Three to start with:

{start_here()}

For a runnable end-to-end walkthrough on real ships and aircraft with `score()`, `try_fix()`, `show(tracks)` and `show(fix)`, see [examples/notebook.ipynb](https://github.com/MaxMil45/StoneSoup/blob/main/examples/notebook.ipynb) and [examples/semi_real.py](https://github.com/MaxMil45/StoneSoup/blob/main/examples/semi_real.py).

## All the examples

{contents(sections)}

{body}
## About this page

The numbers are computed from the recordings by `scripts/make_gallery.py`. CI writes the page again and fails if it differs. Add `&renderer=2d` to a link for the 2D view from above.
"""


if __name__ == "__main__":
    PAGE.write_text(page(), encoding="utf8", newline="\n")
