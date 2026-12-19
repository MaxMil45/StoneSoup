"""Run the demo directly from an uninstalled checkout."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codec"))
from stonesoup_webgpu import demo
from stonesoup_webgpu.demo import DemoCache, LiveFeed, metadata, simulation
from stonesoup_webgpu.stream import (
    HEADER, ROW, StoneSoupWebGPUStream, frame_server, serve_frames, unpack_frame,
)

if __name__ == "__main__":
    demo.CACHE_DIR = Path(__file__).parent / ".cache"
    demo.cli()
