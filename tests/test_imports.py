"""Tests for lazy top-level imports and the monitor function/submodule name collision."""

import subprocess
import sys
import textwrap

import pytest


def _run_fresh(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
        check=True,
    )


def test_package_import_is_lazy():
    result = _run_fresh(
        """
        import sys
        import stonesoup_webgpu

        for mod in ("scipy", "stonesoup", "stonesoup_webgpu.fixing", "stonesoup_webgpu.monitor", "stonesoup_webgpu.notebook"):
            assert mod not in sys.modules, f"{mod} was imported eagerly"
        assert set(stonesoup_webgpu.__all__).issubset(dir(stonesoup_webgpu))
        print("ok")
        """
    )
    assert result.stdout.strip() == "ok"


def test_show_import_stays_lightweight():
    result = _run_fresh(
        """
        import sys
        from stonesoup_webgpu import show

        assert callable(show)
        for mod in ("scipy", "stonesoup", "stonesoup_webgpu.fixing", "stonesoup_webgpu.monitor", "stonesoup_webgpu.recording"):
            assert mod not in sys.modules, f"{mod} was imported eagerly by show"
        print("ok")
        """
    )
    assert result.stdout.strip() == "ok"


@pytest.mark.parametrize(
    "script",
    [
        """
        import sys
        import stonesoup_webgpu.monitor
        from stonesoup_webgpu import monitor

        assert callable(monitor)
        assert callable(stonesoup_webgpu.monitor)
        assert hasattr(sys.modules["stonesoup_webgpu.monitor"], "_settings")
        print("ok")
        """,
        """
        import sys
        from stonesoup_webgpu import monitor
        import stonesoup_webgpu.monitor

        assert callable(monitor)
        assert callable(stonesoup_webgpu.monitor)
        assert hasattr(sys.modules["stonesoup_webgpu.monitor"], "_settings")
        print("ok")
        """,
        """
        import sys
        from stonesoup_webgpu.monitor import _settings
        import stonesoup_webgpu

        assert callable(_settings)
        assert callable(stonesoup_webgpu.monitor)
        assert sys.modules["stonesoup_webgpu.monitor"]._settings is _settings
        print("ok")
        """,
        """
        import importlib
        import stonesoup_webgpu

        mod = importlib.import_module("stonesoup_webgpu.monitor")
        assert hasattr(mod, "_settings")
        assert callable(stonesoup_webgpu.monitor)
        print("ok")
        """,
        """
        import stonesoup_webgpu
        import stonesoup_webgpu.monitor

        assert callable(stonesoup_webgpu.monitor)
        print("ok")
        """,
    ],
)
def test_monitor_function_is_never_shadowed_by_submodule(script):
    assert _run_fresh(script).stdout.strip() == "ok"


def test_star_import_sibling_submodule_reload_and_pickle():
    result = _run_fresh(
        """
        import importlib
        import pickle
        import stonesoup_webgpu as pkg

        ns = {}
        exec("from stonesoup_webgpu import *", ns)
        assert set(pkg.__all__).issubset(ns)
        assert callable(ns["monitor"])
        assert callable(ns["show"])
        assert callable(ns["try_fix"])

        from stonesoup_webgpu import monitor, show, viewer
        assert callable(monitor) and callable(show) and hasattr(viewer, "viewer_dir")

        assert pickle.loads(pickle.dumps(pkg.Score)) is pkg.Score
        assert pickle.loads(pickle.dumps(pkg.Fix)) is pkg.Fix
        assert pickle.loads(pickle.dumps(pkg.Replay)) is pkg.Replay
        assert pickle.loads(pickle.dumps(pkg.monitor)) is pkg.monitor

        score = pkg.Score("run")
        assert pickle.loads(pickle.dumps(score)).name == "run"

        importlib.reload(pkg)
        assert callable(pkg.monitor)
        assert set(pkg.__all__).issubset(dir(pkg))
        print("ok")
        """
    )
    assert result.stdout.strip() == "ok"


def test_submodules_stay_available_as_attributes():
    result = _run_fresh(
        """
        import stonesoup_webgpu as pkg

        for name in ("detections", "diagnosis", "fixing", "notebook", "recording", "scoring", "stream", "viewer"):
            assert name in dir(pkg)
            assert getattr(pkg, name).__name__ == f"stonesoup_webgpu.{name}"
        print("ok")
        """
    )
    assert result.stdout.strip() == "ok"
