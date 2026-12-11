"""The scripted POC demos must keep working: CI runs every scenario end to end."""
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("run_poc", Path(__file__).resolve().parents[1] / "poc" / "run_poc.py")
run_poc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run_poc)


@pytest.mark.parametrize("name", sorted(run_poc.SCENARIOS))
def test_poc_scenario_runs_clean(name, capsys):
    assert run_poc.SCENARIOS[name]() == 0, capsys.readouterr().out
