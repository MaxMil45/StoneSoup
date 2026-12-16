"""Run the wire compatibility and local server checks with python backend/check.py."""
import asyncio
import hashlib
import json
import struct
from math import isnan
from types import SimpleNamespace
from http.client import HTTPConnection
from itertools import islice

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from stream import LiveFeed, StoneSoupWebGPUStream, frame_server, metadata, simulation, unpack_frame


from examples.adsb_live import scans
from examples.compare_trackers import comparison
from stonesoup_webgpu.monitor import _frames


def check_adsb():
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


def check_comparison():
    tracker, truth, _ = comparison()
    for stamp, rows in tracker:
        scan = [(stamp, rows)]
        packet, count, _ = next(_frames(scan, truth))
        if count and not isnan(struct.unpack_from("<f", packet, 16 + 128 * count)[0]):
            tiny, _, _ = next(_frames(scan, truth, truth_gate=1e-9))
            assert all(isnan(v) for v in struct.unpack_from(f"<{6 * count}f", tiny, 16 + 128 * count))
            update = next(t.state for t in rows if getattr(t.state, "hypothesis", None))
            many = [SimpleNamespace(id=i, state=update) for i in range(1025)]
            try:
                next(_frames([(stamp, many)]))
            except ValueError as exc:
                assert "1025" in str(exc) and "1,024" in str(exc)
            else:
                raise AssertionError("Oversized scan accepted")
            break
    else:
        raise AssertionError("Expected a matched update")

    # Replay A through normal tracker iteration in the same deterministic row order.
    tracker, truth, _ = comparison()
    scans = ((stamp, sorted(rows, key=lambda t: tuple(t.state_vector.ravel())))
             for stamp, rows in tracker)
    singles = [packet for packet, _, _ in islice(_frames(scans, truth, compare=None), 24)]
    a, truth, b = comparison()
    b.detector = None
    different = False
    for tick, (packet, active, totals) in enumerate(islice(_frames(a, truth, b), 24)):
        assert packet[:4] == b"SSP1"
        offset, ids, times = 4, [], []
        for side in range(2):
            size, = struct.unpack_from("<I", packet, offset)
            offset += 4
            frame = packet[offset:offset + size]
            offset += size
            if not side:
                assert frame == singles[tick]
            n = active[side]
            assert len(frame) == size == 16 + 152 * n
            seq, seconds, rows = unpack_frame(frame[:16 + 128 * n])
            assert seq == tick
            times.append(seconds)
            ids.append({row[0] for row in rows})
            assert len(ids[-1]) == n and all(1 <= key <= totals[side] for key in ids[-1])
        assert times[0] == times[1] and offset == len(packet)
        different |= ids[0] != ids[1]
    assert tick == 23 and different and min(totals) > 0


def packets(scenario):
    return simulation(StoneSoupWebGPUStream(), scenario=scenario, compare=True)


def check_packets():
    paired, root = hashlib.sha256(), hashlib.sha256()
    for packet in packets("linear"):
        paired.update(packet)
        root.update(packet[:3216])
    print("compare", paired.hexdigest(), "root", root.hexdigest())
    assert paired.hexdigest() == "042f257ab46ddb257fb970f40d9f3fc835f502e852ade2f45c1a4976204c31df"
    assert root.hexdigest() == "2911fd9e895839406ea5ff0eca61fae34b530dca8d2eb6da89715dce0d215f1d"

    # Pin the radar stream too: its RNG order is easy to disturb unnoticed.
    # Trig and LAPACK round differently across platforms, so compare values
    # with a tolerance instead of hashing bytes. A reordered draw moves them
    # by metres, not millimetres.
    late = list(islice(packets("radar"), 100))[-1]
    rows = [unpack_frame(late[i:i + 3216])[2][12] for i in (0, 3216)]
    truth = struct.unpack_from("<6f", late, 6432 + 12 * 24)
    expected = {
        "truth": (1650.521, 3.708, 1537.405, -14.198, 595.066, -4.301),
        "ekf": (1608.257, -29.465, 1521.626, -34.643, 579.437, -9.248),
        "ukf": (1678.609, 19.600, 1551.518, -14.223, 585.303, -3.862),
    }
    for name, actual in (("truth", truth), ("ekf", rows[0][4:10]), ("ukf", rows[1][4:10])):
        assert all(abs(x - y) < .05 for x, y in zip(actual, expected[name])), (name, actual)

    radar = list(islice(packets("radar"), 4))
    assert len(radar) == 4 and radar == list(islice(packets("radar"), 4))
    for tick, packet in enumerate(radar):
        assert len(packet) == 7032
        for index in range(2):
            seq, _, rows = unpack_frame(packet[index*3216:(index+1)*3216])
            assert seq == tick and all(row[1] == index + 1 for row in rows)
    return radar[0]


async def check_server(packet):
    origin = "http://localhost:5173"
    info = metadata("radar")
    async with frame_server(lambda compare: [packet], metadata=info, port=0) as server:
        port = server.sockets[0].getsockname()[1]
        url = f"ws://127.0.0.1:{port}/compare"
        try:
            async with connect(url, origin="https://foreign.example"):
                raise AssertionError("Foreign browser origin accepted")
        except InvalidStatus as error:
            assert error.response.status_code == 403
        async with connect(url, origin=origin) as socket:
            assert await socket.recv() == packet

        def fetch():
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/metadata", headers={"Origin": origin})
            with conn.getresponse() as response:
                assert response.status == 200
                assert response.getheader("Access-Control-Allow-Origin") == origin
                assert json.load(response) == info
            conn.close()

        await asyncio.to_thread(fetch)


async def check_live():
    feed = LiveFeed("linear", 2, 17)
    async with frame_server(feed, metadata=feed.info, port=0) as server:
        port = server.sockets[0].getsockname()[1]
        url = f"ws://127.0.0.1:{port}"
        clock = asyncio.create_task(feed.run())
        try:
            async with asyncio.timeout(5), connect(url) as first:
                for _ in range(4):
                    await first.recv()
                async with connect(url + "/compare") as late:
                    packet = await late.recv()
                    seq, _, _ = unpack_frame(packet[:272])
                    assert seq >= 3
                    # Compare the next tick since the initial snapshot may already
                    # have been consumed on the first connection.
                    packet = await late.recv()
                    root = await first.recv()
                    while unpack_frame(root)[0] < unpack_frame(packet[:272])[0]:
                        root = await first.recv()
                    assert packet.startswith(root)

                def fetch():
                    conn = HTTPConnection("127.0.0.1", port, timeout=3)
                    conn.request("GET", "/metadata")
                    with conn.getresponse() as response:
                        info = json.load(response)
                    conn.close()
                    return info

                info = await asyncio.to_thread(fetch)
                assert info["mode"] == "live" and info["seed"] == 17
                assert info["tick"] > seq and info["active_tracks"] == 2
        finally:
            clock.cancel()
            await asyncio.gather(clock, return_exceptions=True)


if __name__ == "__main__":
    check_adsb()
    check_comparison()
    asyncio.run(check_server(check_packets()))
    asyncio.run(check_live())
