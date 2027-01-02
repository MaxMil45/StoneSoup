"""Live Stone Soup consistency monitoring."""

from __future__ import annotations

import importlib
import sys
import types
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .fixing import Fix, try_fix
    from .monitor import monitor
    from .notebook import show
    from .recording import Replay, record
    from .scoring import Score, monte_carlo, score
    from .stream import StoneSoupWebGPUStream, frame_server, serve_frames, unpack_frame
    from .viewer import has_bundled_viewer, viewer_dir

_EXPORTS: dict[str, tuple[str, str]] = {
    "monitor": ("monitor", "monitor"),
    "record": ("recording", "record"),
    "Replay": ("recording", "Replay"),
    "score": ("scoring", "score"),
    "Score": ("scoring", "Score"),
    "monte_carlo": ("scoring", "monte_carlo"),
    "try_fix": ("fixing", "try_fix"),
    "Fix": ("fixing", "Fix"),
    "show": ("notebook", "show"),
    "StoneSoupWebGPUStream": ("stream", "StoneSoupWebGPUStream"),
    "frame_server": ("stream", "frame_server"),
    "serve_frames": ("stream", "serve_frames"),
    "unpack_frame": ("stream", "unpack_frame"),
    "has_bundled_viewer": ("viewer", "has_bundled_viewer"),
    "viewer_dir": ("viewer", "viewer_dir"),
}

# Submodules that `import stonesoup_webgpu` has always made available as attributes.
_SUBMODULES = frozenset({"detections", "diagnosis", "fixing", "notebook", "recording", "scoring", "stream", "viewer"})

__all__ = [
    "monitor",
    "record",
    "Replay",
    "score",
    "Score",
    "monte_carlo",
    "try_fix",
    "Fix",
    "show",
    "StoneSoupWebGPUStream",
    "frame_server",
    "serve_frames",
    "unpack_frame",
    "has_bundled_viewer",
    "viewer_dir",
]


class _LazyPackage(types.ModuleType):
    def __setattr__(self, name: str, value: Any) -> None:
        # Importing stonesoup_webgpu.monitor sets the submodule on the package,
        # which would otherwise hide the public monitor() function.
        if name == "monitor" and isinstance(value, types.ModuleType) and value.__name__ == f"{__name__}.monitor":
            return
        super().__setattr__(name, value)


def __getattr__(name: str) -> Any:
    if name in _SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(f".{module_name}", __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)


sys.modules[__name__].__class__ = _LazyPackage
