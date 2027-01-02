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

    # Cell 1: harbour ships score and show(tracks)
    harbour_text = _outputs_text(code_cells[1])
    assert "Harbour ships:" in harbour_text
    assert "NIS/DOF" in harbour_text
    assert any(
        "text/html" in out.get("data", {})
        and ("<iframe" in "".join(out["data"]["text/html"]) or "stonesoup" in "".join(out["data"]["text/html"]).lower())
        for out in code_cells[1].get("outputs", [])
    )

    # Cell 2: semi-real bearing fault and show(fix)
    fault_text = _outputs_text(code_cells[2])
    assert "Fault added before try_fix(): +6.0 deg bearing offset from scan 14 (seed 2027)." in fault_text
    assert "bearing offset" in fault_text
    assert "+6 deg" in fault_text
    assert "from scan 14" in fault_text
    assert "it only hides it" in fault_text
    assert any(
        "text/html" in out.get("data", {})
        and ("<iframe" in "".join(out["data"]["text/html"]) or "stonesoup" in "".join(out["data"]["text/html"]).lower())
        for out in code_cells[2].get("outputs", [])
    )

    # Cell 3: healthy control declines
    healthy_text = _outputs_text(code_cells[3])
    assert "can't tell" in healthy_text
    assert "too cautious" in healthy_text
