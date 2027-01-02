"""Execute examples/notebook.ipynb from a clean kernel so the worked examples cannot go stale."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "examples" / "notebook.ipynb"


def _outputs_text(cell: dict) -> str:
    parts = []
    for out in cell.get("outputs", []):
        if out.get("output_type") == "stream":
            parts.append("".join(out.get("text", ())))
        elif out.get("output_type") in ("execute_result", "display_data"):
            data = out.get("data", {})
            if "text/plain" in data:
                parts.append("".join(data["text/plain"]))
    return "\n".join(parts)


def test_committed_notebook_has_no_large_outputs():
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    assert NOTEBOOK.stat().st_size < 32_768
    for cell in nb["cells"]:
        if cell["cell_type"] == "code":
            assert cell.get("outputs") == []
            assert cell.get("execution_count") is None


def test_notebook_runs_from_clean_kernel():
    nbclient = pytest.importorskip("nbclient")
    nbformat = pytest.importorskip("nbformat")
    pytest.importorskip("ipykernel")

    nb = nbformat.read(NOTEBOOK, as_version=4)
    client = nbclient.NotebookClient(
        nb,
        timeout=120,
        kernel_name="python3",
        resources={"metadata": {"path": str(ROOT)}},
    )
    executed = client.execute()

    code_cells = [cell for cell in executed["cells"] if cell["cell_type"] == "code"]
    assert len(code_cells) == 5

    # Cell 1: harbour ships before (anonymous GNN) and after (keyed by MMSI)
    harbour_text = _outputs_text(code_cells[1])
    assert "Before (anonymous GNN): 1039/1374" in harbour_text
    assert "After (keyed by MMSI): 0/1336" in harbour_text
    assert "NIS/DOF" in harbour_text
    assert any(
        "text/html" in out.get("data", {})
        and ("<iframe" in "".join(out["data"]["text/html"]) or "stonesoup" in "".join(out["data"]["text/html"]).lower())
        for out in code_cells[1].get("outputs", [])
    )
    # A source checkout without a built viewer shows its own note, which ends the same way.
    assert "run this cell again" in harbour_text

    # Cell 2: frozen 30-run trial summary, offset seed 1 and healthy seed 1
    trial_text = _outputs_text(code_cells[2])
    assert "EWG72U, DIBEC, VIR118, BAW80W" in trial_text
    assert "Offset case, seed 1 (no cause named):" in trial_text
    assert "Healthy control, seed 1 (no cause named):" in trial_text
    assert (
        "recorded paths, simulated sensor, added fault, 10 seeds, 4 aircraft: too few to be a reliability figure"
        in trial_text
    )
    assert "9/10" in trial_text and "8/10" in trial_text and "10/10" in trial_text
    assert "can't tell" in trial_text
    assert any(
        "text/html" in out.get("data", {})
        and ("<iframe" in "".join(out["data"]["text/html"]) or "stonesoup" in "".join(out["data"]["text/html"]).lower())
        for out in code_cells[2].get("outputs", [])
    )

    # Cell 3: plain-float bearing offset with no cause named
    bearing_text = _outputs_text(code_cells[3])
    assert "Semi-real radar (+6.0 deg)" in bearing_text
    assert "can't tell" in bearing_text

    # Cell 4: runnable snippet on notebook's own tracks
    own_text = _outputs_text(code_cells[4])
    assert "Harbour check: NIS/DOF =" in own_text


def test_trial_table_matches_a_fresh_run(monkeypatch):
    # The notebook prints a stored table, so rerun all 30 trials to catch it going out of date.
    monkeypatch.syspath_prepend(str(ROOT / "examples"))
    import semi_real

    assert semi_real.run_trial() == semi_real.TRIAL_TABLE


def test_ships_start_with_the_uncertainty_of_their_first_report(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "examples"))
    import semi_real

    tracks, *_ = semi_real.run_harbour_by_mmsi()
    assert semi_real.count_ship_swaps(tracks) == (0, 1336)
    for track in tracks:
        assert track[0].covar[0, 0] == track[0].covar[2, 2] == semi_real.HARBOUR_SIGMA**2


def test_harbour_replay_shows_the_fleet_and_keeps_the_scores(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "examples"))
    import semi_real

    from stonesoup_webgpu import score

    scans, sensor, *_ = semi_real.load_harbour_scans()
    tracks, *_ = semi_real.run_harbour_by_mmsi(scans, sensor)
    frames = [len(shown) for _, shown in semi_real.harbour_replay(tracks, scans)]
    assert len(frames) == 40 and min(frames[5:]) > 100
    before, drawn = score(tracks).nis, score(semi_real.harbour_replay(tracks, scans)).nis
    assert drawn.ratio == pytest.approx(before.ratio)
