import json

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
