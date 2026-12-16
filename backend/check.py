"""Run the wire compatibility and local server checks with python backend/check.py."""
import asyncio
import hashlib
import json
from http.client import HTTPConnection
from itertools import islice

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from stream import StoneSoupWebGPUStream, frame_server, metadata, simulation, unpack_frame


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


if __name__ == "__main__":
    asyncio.run(check_server(check_packets()))
