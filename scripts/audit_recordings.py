"""Compare SSR2 fix recommendations with independently labelled recordings."""

import json
from math import isfinite
from collections import Counter
from pathlib import Path

from stonesoup_webgpu.fixing import CAUSES, EXPLAINS, HIDES, UNSURE
from stonesoup_webgpu.reader import MAX_RECORDING, open_session


def consistency_change(fix):
    """Track NIS calibration separately from whether the cause was identified."""
    ratios = [(fix.get(side) or {}).get("nis") for side in ("before", "after")]
    if any(type(x) not in (float, int) or not isfinite(x) or x < 0 for x in ratios):
        return "nis_unavailable"
    before, after = (abs(x - 1) for x in ratios)
    if after > before:
        return "nis_farther_from_one"
    return "nis_closer_to_one" if after < before else "nis_unchanged"


def position_change(frames):
    """Compare only unique, identical truth positions at the same timestamp."""
    totals = [0.0, 0.0]
    matched = 0
    unmatched = 0
    for frame in frames:
        if not frame.pair:
            continue
        sides = []
        for side in frame.pair:
            errors = {}
            for row, truth in zip(side.tracks, side.truth or []):
                if truth is None or row.state_dim != row.truth_dim:
                    continue
                axes = range(0, row.state_dim, 2)
                key = tuple(truth[k] for k in axes)
                square = sum((row.mean[k] - truth[k]) ** 2 for k in axes)
                if isfinite(square):
                    errors[key] = None if key in errors else square
            sides.append(errors)
        a, b = sides
        for key in a.keys() | b.keys():
            if a.get(key) is None or b.get(key) is None:
                unmatched += 1
                continue
            matched += 1
            totals[0] += a[key]
            totals[1] += b[key]
    if not matched:
        return "position_unavailable", matched, unmatched
    if totals[1] > totals[0]:
        return "position_worse", matched, unmatched
    return ("position_better" if totals[1] < totals[0] else "position_unchanged"), matched, unmatched


def audit(cases):
    groups = {}
    seen = set()
    sessions = set()
    for case in cases:
        source, expected = case["source"], case["expected"]
        if source not in ("recorded", "simulated") or expected not in {*CAUSES, "clean"}:
            raise ValueError("Unknown source or expected fault")
        path = Path(case["file"]).resolve()
        if path in seen:
            raise ValueError("Duplicate recording")
        seen.add(path)
        with path.open("rb") as stream:
            frames, metadata = open_session(stream.read(MAX_RECORDING + 1))
        fix = metadata.get("fix") or {}
        session = metadata.get("session_id")
        if not isinstance(session, str) or not session or fix.get("session_id") != session:
            raise ValueError("Missing or mismatched fix session")
        if session in sessions:
            raise ValueError("Duplicate session")
        sessions.add(session)
        verdict = fix.get("verdict")
        if verdict not in (EXPLAINS, HIDES, UNSURE):
            raise ValueError("A completed fix check is required for every recording")
        if verdict == EXPLAINS and fix.get("cause") not in CAUSES:
            raise ValueError("Missing or unknown recommended cause")
        group = groups.setdefault(source, {}).setdefault(expected, Counter())
        group["total"] += 1
        if verdict == EXPLAINS:
            group[consistency_change(fix)] += 1
            outcome, matched, unmatched = position_change(frames)
            group[outcome] += 1
            group["matched_positions"] += matched
            group["unpaired_or_ambiguous_positions"] += unmatched
        if verdict != EXPLAINS:
            group["abstained"] += 1
        elif fix["cause"] == expected:
            group["correct_cause"] += 1
        else:
            group["wrong_cause"] += 1
    if not seen:
        raise ValueError("Empty recording list")
    return groups


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    manifest = parser.parse_args().manifest
    rows = json.loads(manifest.read_text(encoding="utf-8"))
    for row in rows:
        row["file"] = manifest.parent / row["file"]
    print(json.dumps(audit(rows), indent=2, sort_keys=True))
