"""The guided examples page is generated from the recordings, so its quoted values cannot drift."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import make_gallery  # noqa: E402


def test_committed_page_matches_the_recordings():
    assert make_gallery.PAGE.read_text(encoding="utf8") == make_gallery.page(), (
        "docs/gallery.md is out of date: run python scripts/make_gallery.py"
    )


def test_links_name_real_frames_of_bundled_samples():
    page = make_gallery.PAGE.read_text(encoding="utf8")
    links = re.findall(r"\]\(\.\./\?recording=samples/([\w.]+)&frame=(\d+)&tracker=([ab])\)", page)
    assert len(links) >= 12
    sizes = {name: len(make_gallery.recording(name)) for name, _, _ in links}
    for name, frame, _ in links:
        assert (ROOT / "examples" / name).is_file() and int(frame) < sizes[name]


def test_the_crossing_list_covers_each_kind_of_event_for_both_trackers():
    frames = make_gallery.recording("crossing.ssr")
    events = make_gallery.crossing_events(frames)
    kinds = {text.split(".")[0][:12] for _, _, text in events}
    assert len(kinds) >= 4
    assert {tracker for _, tracker, _ in events} == {"a", "b"}
    assert [e[0] for e in events] == sorted(e[0] for e in events)
