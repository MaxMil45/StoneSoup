"""Live ADS-B positions corrected for reported position age."""
import argparse
import json
import math
import shutil
import struct
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from itertools import islice
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.updater.kalman import KalmanUpdater

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stonesoup_webgpu import monitor
from stonesoup_webgpu.monitor import _frames

AIRPORTS = dict(LHR=(51.47, -.4543), JFK=(40.6413, -73.7781), ATL=(33.64, -84.428),
                AMS=(52.31, 4.76), SFO=(37.62, -122.38), SYD=(-33.94, 151.18))
CREDIT = "Data: adsb.lol (ODbL)"


def ecef(lat, lon, h):
    p, l = np.radians([lat, lon])
    e2 = 6.69437999014e-3
    n = 6378137 / np.sqrt(1 - e2 * np.sin(p)**2)
    return np.array([(n+h)*np.cos(p)*np.cos(l), (n+h)*np.cos(p)*np.sin(l),
                     (n*(1-e2)+h)*np.sin(p)])


def enu(origin, lat, lon, h):
    p, l = np.radians(origin)
    east = [-np.sin(l), np.cos(l), 0]
    up = [np.cos(p)*np.cos(l), np.cos(p)*np.sin(l), np.sin(p)]
    return np.array([east, np.cross(up, east), up]) @ (ecef(lat, lon, h) - ecef(*origin, 0))


def scans(polls, origin, interval=5, ground=False, process_noise=(1., 1., .2)):
    # Over 5 s, sqrt(q*dt) allows ~2.2 m/s horizontal and ~1 m/s vertical
    # velocity drift per axis. Sustained turns and climb transitions stand out.
    predictor = KalmanPredictor(CombinedLinearGaussianTransitionModel(
        [ConstantVelocity(q) for q in process_noise]))
    updater = KalmanUpdater()
    active = {}
    previous_scan = None
    for poll in polls:
        stamp = datetime.fromtimestamp(poll["now"]/1000, timezone.utc)
        fresh = set()
        for a in poll["ac"]:
            key = a.get("hex")
            alt = a.get("alt_geom")
            if alt is None:
                alt = a.get("alt_baro")
            if "ground" in (alt, a.get("alt_baro")):
                if not ground:
                    continue
                alt = 0
            # Aircraft with no usable altitude are tracked on position alone (2 DOF).
            has_alt = isinstance(alt, (float, int)) and math.isfinite(alt)
            fix = a.get("lat"), a.get("lon")
            if not key or key in fresh or not all(isinstance(x, (float, int)) and math.isfinite(x) for x in fix):
                continue
            age = a.get("seen_pos") or 0
            if not 0 <= age < 60:
                continue
            measured = stamp - timedelta(seconds=age)
            if previous_scan is not None and measured <= previous_scan:
                continue
            pos = enu(origin, *fix, alt*.3048 if has_alt else 0)
            if key in active:
                track, last = active[key]
                if (measured-last).total_seconds() <= .1:
                    continue
                prior = track.state
            else:
                speed = (a.get("gs") or 0)*.514444
                angle = math.radians(a.get("track") or 0)
                rate = a.get("geom_rate")
                if rate is None:
                    rate = a.get("baro_rate")
                v = [speed*math.sin(angle), speed*math.cos(angle), (rate or 0)*.3048/60]
                var = 12**2 if a.get("gs") is not None and a.get("track") is not None else 100**2
                vertical = 3**2 if rate is not None else 20**2
                prior = GaussianState(np.column_stack((pos, v)).reshape(6, 1),
                                      np.diag([1e6, var, 1e6, var, 1e6, vertical]), measured)
                track = Track(id=key)
            # NACp gives a 95% horizontal radius. Allow residual timestamp
            # jitter along the flight direction and 25-100 ft altitude steps.
            radius = {5: 926, 6: 556, 7: 185, 8: 92.6, 9: 30, 10: 10, 11: 3}
            sigma = max(10, radius.get(a.get("nac_p"), 75)/2.45)
            noise = np.diag([sigma**2, sigma**2, 12.**2][:3 if has_alt else 2])
            jitter = .15 * np.asarray(prior.state_vector).ravel()[[1, 3]]
            noise[:2, :2] += np.outer(jitter, jitter)
            model = LinearGaussian(6, [0, 2, 4][:3 if has_alt else 2], noise)
            name = (a.get("flight") or "").strip() or a.get("r") or key
            measurement = Detection(pos[:3 if has_alt else 2, None], timestamp=measured, measurement_model=model,
                                    metadata={"callsign": name})
            prediction = predictor.predict(prior, timestamp=measured)
            track.append(updater.update(SingleHypothesis(prediction, measurement)))
            active[key] = track, measured
            fresh.add(key)
        for key, (track, last) in list(active.items()):
            if (stamp-last).total_seconds() >= 60:
                del active[key]
            elif key not in fresh:
                track.append(predictor.predict(track.state, timestamp=stamp))
            if len(track) > 64:
                del track.states[:-64]
                del track.metadatas[:-64]
        previous_scan = stamp
        yield stamp, {entry[0] for entry in active.values()}


def feed(origin, radius, interval):
    request = Request(f"https://api.adsb.lol/v2/point/{origin[0]}/{origin[1]}/{radius}",
                      headers={"User-Agent": "StoneSoup-WebGPU/1.0 live aircraft viewer"})
    retry = previous = last_source = 0
    delay = interval
    while True:
        start = time.monotonic()
        poll = None
        if start >= retry:
            try:
                with urlopen(request, timeout=5) as response:
                    poll = json.load(response)
                if (not isinstance(poll, dict) or not isinstance(poll.get("ac"), list)
                        or not isinstance(poll.get("now"), (float, int))
                        or not math.isfinite(poll["now"])):
                    raise ValueError("Invalid aircraft response")
                delay = interval
            except (OSError, ValueError) as error:
                delay = min(120, delay*2)
                if isinstance(error, HTTPError) and error.code == 429:
                    value = error.headers.get("Retry-After", "")
                    try:
                        wait = int(value) if value.isdigit() else parsedate_to_datetime(value).timestamp()-time.time()
                        delay = max(delay, wait)
                    except (TypeError, ValueError, OverflowError):
                        pass
                retry = time.monotonic()+delay
                print(f"{error}, retry in {delay:g}s", file=sys.stderr)
                poll = None
        if poll is None or poll["now"] <= last_source:
            # Extrapolate across outages and repeated API snapshots.
            poll = {"now": previous + interval*1000 if previous else time.time()*1000, "ac": []}
        else:
            last_source = poll["now"]
            # If the outage clock ran ahead, let the source catch up without
            # moving measurements forward or predicting backwards.
            if last_source <= previous:
                poll = {"now": previous + 1, "ac": []}
        previous = poll["now"]
        yield poll
        time.sleep(max(0, start+interval-time.monotonic()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--airport", choices=AIRPORTS, default="LHR")
    parser.add_argument("--lat", type=float)
    parser.add_argument("--lon", type=float)
    parser.add_argument("--ground", action="store_true")
    parser.add_argument("--radius", type=float, default=30)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--record", type=int)
    args = parser.parse_args()
    if not 1 <= args.interval < math.inf or not 0 < args.radius < math.inf:
        parser.error("Use interval >= 1 and a positive radius")
    origin = AIRPORTS[args.airport]
    name = "ADS-B " + args.airport
    place = {"lat": origin[0], "lon": origin[1], "name": args.airport}
    if args.lat is not None or args.lon is not None:
        if None in (args.lat, args.lon) or not (-90 <= args.lat <= 90 and -180 <= args.lon <= 180):
            parser.error("Supply valid --lat and --lon together")
        origin = args.lat, args.lon
        name = f"ADS-B {args.lat:g}, {args.lon:g}"
        place = {"lat": args.lat, "lon": args.lon}
    tracker = scans(feed(origin, args.radius, args.interval), origin, args.interval, args.ground)
    if args.record is None:
        monitor(tracker, name=name, coast=True, attribution=CREDIT, port=args.port,
                rate_hz=1/args.interval, origin=(place["lat"], place["lon"], place.get("name")))
        return
    if not 1 <= args.record <= 1600:
        parser.error("Record between 1 and 1600 ticks for the viewer")
    info = dict(format_version=1, scenario=name, attribution=CREDIT,
                rate_hz=1/args.interval, frame_count=args.record, origin=place)
    frames = _frames(tracker, coast=True, metadata=info)
    with tempfile.TemporaryFile() as body:
        for packet, _, _ in islice(frames, args.record):
            body.write(struct.pack("<I", len(packet)) + packet)
        header = json.dumps(info).encode()
        if body.tell() + 8 + len(header) > 32 * 1024**2:
            parser.error("Recording exceeds 32 MiB. Use fewer ticks or a smaller radius.")
        body.seek(0)
        with tempfile.NamedTemporaryFile(suffix=".ssr", delete=False) as out:
            out.write(b"SSR2" + struct.pack("<I", len(header)) + header)
            shutil.copyfileobj(body, out)
            print(out.name)


if __name__ == "__main__":
    main()
