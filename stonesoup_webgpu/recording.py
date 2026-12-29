"""Write recordings without a browser, and play finished tracks back."""

import json
import warnings
from collections.abc import Collection
from pathlib import Path

from stonesoup.types.multihypothesis import MultipleHypothesis
from stonesoup.types.track import Track
from stonesoup.types.update import Update
from stonesoup_webgpu_codec import pack_recording

# What the viewer opens: 1,600 frames within 32 MiB, with room for the metadata.
MAX_FRAMES = 1600
MAX_BYTES = 32 * 1024 * 1024 - 128 * 1024


class Recorder:
    """Collect packets and write them as ``run.ssr``, then ``run-2.ssr`` and so on when a file is full."""

    def __init__(self, path):
        self.path = Path(path)
        if self.path.suffix != ".ssr":
            raise ValueError("A recording needs a name that ends in .ssr")
        if not self.path.parent.is_dir():
            raise FileNotFoundError(f"No directory {self.path.parent}")
        self.paths: list[Path] = []
        self.packets: list[bytes] = []
        self.size = 0
        self.info: dict = {}

    def add(self, packet, info):
        if self.packets and (len(self.packets) == MAX_FRAMES or self.size + len(packet) + 4 > MAX_BYTES):
            self._write()
        self.packets.append(packet)
        self.size += len(packet) + 4
        self.info = info

    def close(self):
        """Write what is left and return the paths."""
        if self.packets:
            self._write()
        return self.paths

    def _write(self):
        number = len(self.paths) + 1
        path = self.path if number == 1 else self.path.with_name(f"{self.path.stem}-{number}.ssr")
        info = {k: v for k, v in self.info.items() if k not in ("lag_ms", "tick", "status")}
        info["frame_count"] = len(self.packets)
        if len(json.dumps(info)) > 65000:
            info.pop("overlays", None)
            warnings.warn("The ground overlays don't fit in the recording and are left out", stacklevel=2)
        path.write_bytes(pack_recording(self.packets, info))
        self.paths.append(path)
        self.packets, self.size = [], 0


def record(tracker, path, **options):
    """Run a tracker to its end as fast as it goes and write a recording. Returns the list of files.

    Takes the options of ``monitor()`` that describe the run (``truths``, ``compare``, ``name`` and so on). There is
    no server and no pacing. The viewer opens at most 1,600 scans or 32 MiB, so a longer run continues in
    ``run-2.ssr``, ``run-3.ssr`` and so on. ``tracker`` may also be a finished track or a collection of them.
    """
    from .monitor import _settings, _source

    recorder = Recorder(path)
    info, frames = _source(**_settings(tracker, **options))
    try:
        for packet, *_ in frames:
            if packet[:4] == b"SSX1":
                info["format_version"] = 2
            recorder.add(packet, info)
    finally:  # A tracker that fails still leaves the scans up to the error.
        recorder.close()
    return recorder.paths


def as_tracker(source):
    """``source`` itself, or a Replay when it is a finished Track or a collection of them, such as ``tracker.tracks``."""
    if isinstance(source, Track):
        return Replay([source])
    if not isinstance(source, Collection) or not any(isinstance(item, Track) for item in source):
        return source
    tracks = list(source)
    for item in tracks:
        if not isinstance(item, Track):
            raise TypeError(f"Expected only tracks, but this collection also has a {type(item).__name__}")
    return Replay(tracks)


class Replay:
    """Play finished tracks back scan by scan, for ``monitor()``, ``record()`` and ``score()``.

    ``monitor(Replay(tracks))`` shows a run that is already over, and ``monitor(Replay(a), compare=Replay(b))``
    compares two. A scan is every distinct time in the tracks. Tracks keep their IDs and metadata, and a track is
    shown from its first state to its last.
    """

    def __init__(self, tracks):
        self.tracks = [tracks] if isinstance(tracks, Track) else list(tracks)
        self.times = sorted({s.timestamp for t in self.tracks for s in t.states if s.timestamp is not None})
        self.shown = {}
        self.position = [0] * len(self.tracks)

    def has_detections(self):
        """True when any state carries a single-detection hypothesis."""
        for track in self.tracks:
            for state in track.states:
                hypothesis = getattr(state, "hypothesis", None)
                if (
                    isinstance(state, Update)
                    and hypothesis
                    and not isinstance(hypothesis, MultipleHypothesis)
                    and getattr(hypothesis, "measurement", None) is not None
                ):
                    return True
        return False

    @property
    def detector(self):
        # A comparison reads the scan times from the first tracker. There are no detections left to give.
        return ((time, set()) for time in self.times)

    @detector.setter
    def detector(self, value):  # monitor() wraps a tracker's detector to see its detections.
        pass

    def update_tracker(self, time, detections=()):
        """The tracks as they were at ``time``."""
        current = set()
        for i, track in enumerate(self.tracks):
            states, start = track.states, self.position[i]
            if start == len(states):
                continue  # Over since an earlier scan.
            shown = self.shown.get(i)
            while self.position[i] < len(states) and states[self.position[i]].timestamp <= time:
                state = states[self.position[i]]
                if shown is None:
                    shown = self.shown[i] = Track(id=track.id, init_metadata=dict(track.metadata))
                shown.append(state)
                self.position[i] += 1
            if shown is not None:
                current.add(shown)
        return time, current

    def __iter__(self):
        for time in self.times:
            yield self.update_tracker(time)
