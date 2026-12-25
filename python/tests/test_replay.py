import shutil

import pytest

from shopfloor_mcp.replay import ROOT, SCENARIOS, HarnessError, replay


@pytest.mark.parametrize("path", sorted(SCENARIOS.glob("*.json")), ids=lambda p: p.stem)
def test_scenario_matches_its_recording(path):
    replay(path)


def test_a_changed_answer_fails_the_replay(tmp_path):
    data = shutil.copytree(ROOT / "data", tmp_path / "data")
    inspections = data / "mes" / "inspections.csv"
    lines = inspections.read_text(encoding="utf-8").splitlines()
    k = next(i for i, line in enumerate(lines) if line.startswith("WO-2003") and "BRIDGE" in line)
    lines[k] = lines[k].replace("fail,BRIDGE,PRINTER,Q2", "pass,,,")
    inspections.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    with pytest.raises(HarnessError, match="differs from its recording"):
        replay(SCENARIOS / "is_line_2_healthy_now.json", data)
