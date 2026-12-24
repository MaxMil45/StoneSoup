"""A viewer that opens late, reconnects or watches the end of a run learns what happened."""
import asyncio
import time
from datetime import datetime, timedelta
from threading import Event

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from stonesoup_webgpu.monitor import monitor
from stonesoup_webgpu.stream import unpack_frame


def scans(count, error=None, hold=None):
    for k in range(count):
        yield datetime(2026, 1, 1) + timedelta(seconds=k), []
    if hold is not None:
        hold.wait(20)
    if error is not None:
        raise error


async def read(url, until=None):
    seen = []
    async with connect(url) as socket:
        try:
            while until is None or len(seen) < until:
                seen.append(unpack_frame(await socket.recv())[0])
        except ConnectionClosed as closed:
            return seen, closed.rcvd.reason
    return seen, None


def test_a_late_viewer_gets_the_whole_run_and_a_returning_one_the_rest():
    handle = monitor(scans(30), port=0, rate_hz=1000, block=False, linger=True)
    try:
        time.sleep(0.5)  # The tracker has finished by now.
        assert asyncio.run(read(handle.url + "/?after=-1", 30))[0] == list(range(30))
        session = handle._info["session_id"]
        assert asyncio.run(read(f"{handle.url}/?session={session}&after=26", 3))[0] == [27, 28, 29]
        assert asyncio.run(read(f"{handle.url}/?session=other&after=26", 30))[0] == list(range(30))
        assert asyncio.run(read(handle.url, 1))[0] == [29]  # A client that doesn't ask gets the newest scan.
    finally:
        handle.stop()


@pytest.mark.parametrize("error, reason", [(None, "finished"), (RuntimeError("boom"), "failed: RuntimeError: boom")])
def test_the_viewer_is_told_why_a_run_ended(error, reason):
    hold = Event()
    handle = monitor(scans(3, error, hold), port=0, rate_hz=1000, block=False)

    async def watch():
        task = asyncio.create_task(read(handle.url + "/?after=-1"))
        await asyncio.sleep(0.3)
        hold.set()
        return await task

    assert asyncio.run(watch()) == ([0, 1, 2], reason)
    if error is None:
        handle.wait()
    else:
        with pytest.raises(RuntimeError, match="boom"):
            handle.wait()


def test_stop_does_not_wait_for_a_detector_that_never_returns():
    hold = Event()
    handle = monitor(scans(1, hold=hold), port=0, rate_hz=1000, block=False)
    time.sleep(0.2)
    start = time.perf_counter()
    handle.stop(timeout=0.2)
    assert time.perf_counter() - start < 3
    hold.set()
