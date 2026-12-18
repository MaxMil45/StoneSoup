import json

import pytest

from examples.adsb_live import scans
from stonesoup_webgpu.monitor import _frames
from stream import unpack_frame


def test_adsb_scans_labels_and_coasting():
    poll = json.loads("""{"now":100000,"ac":[
        {"hex":"abc001","flight":" TEST01 ","lat":51.01,"lon":0,"alt_geom":1000},
        {"hex":"abc002","r":"REG02","lat":51,"lon":0,"alt_baro":2000},
        {"hex":"abc003","lat":51,"lon":0,"alt_baro":"ground"}]}""")
    stale = dict(poll, now=102000, ac=[dict(poll["ac"][0], lat=51.012, seen_pos=2)])
    moved = dict(poll, now=104000, ac=[dict(poll["ac"][0], lat=51.011, seen_pos=.75)])
    polls = [poll, stale, moved]
    stamp, tracks = list(scans(polls, (51, 0)))[-1]
    assert (stamp-next(t for t in tracks if t.id == "abc001").timestamp).total_seconds() == .75
    info = {}
    frames = _frames(scans(polls, (51, 0)), coast=True, metadata=info)
    rows = [unpack_frame(packet)[2] for packet, _, _ in frames]
    assert sorted(info["labels"].values()) == ["REG02", "TEST01"]
    first, coast, update = [next(r for r in group if info["labels"][str(r[0])] == "TEST01")
                            for group in rows]
    assert 1100 < first[6] < 1120
    assert coast[2] == 2 and coast[-3:] == first[-3:]
    assert not update[2] & 2 and update[-1] < first[-1]
    assert [n for _, n, _ in _frames(scans(polls, (51, 0)), coast=False)] == [2, 0, 1]


def test_aircraft_without_altitude_use_two_dof_and_mixed_anis():
    full = {"hex": "abc001", "flight": "FULL", "lat": 51.01, "lon": 0, "alt_geom": 1000}
    flat = {"hex": "abc002", "flight": "FLAT", "lat": 51.0, "lon": 0}
    polls = [{"now": 100000 + 5000*i, "ac": [dict(full, lat=51.01 + .001*i), dict(flat, lat=51 + .001*i)]}
             for i in range(3)]
    # The second aircraft reports altitude from the third poll on: 2 DOF, 2 DOF, then 3.
    polls[2]["ac"][1]["alt_baro"] = 3000
    info = {}
    rows = [unpack_frame(p)[2] for p, _, _ in _frames(scans(polls, (51, 0)), metadata=info)]
    def by_name(group, name):
        return next(r for r in group if info["labels"][str(r[0])] == name)
    assert [by_name(g, "FULL")[3] for g in rows] == [3, 3, 3]
    assert [by_name(g, "FLAT")[3] for g in rows] == [2, 2, 3]
    bounds = [by_name(g, "FLAT")[-1] for g in rows]
    from scipy.stats import chi2
    assert bounds == [pytest.approx(chi2.ppf(.95, d) / n, rel=1e-5) for n, d in [(1, 2), (2, 4), (3, 7)]]
