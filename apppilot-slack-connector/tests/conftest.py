import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BASE_POLICY = {
    "mode": "live",
    "protected": {"names": ["super-admins", "site-admins"], "patterns": ["admin@*", "svc-*"]},
    "limits": {"max_writes_per_hour": 20, "max_targets_per_action": 10},
    "approvals": {"ttl_minutes": 30, "two_person": ["disable_account"]},
}


@pytest.fixture
def make_config(tmp_path):
    def _make(targets: dict, policy: dict | None = None) -> Path:
        cfg = {"state_dir": str(tmp_path / "state"), "policy": policy or BASE_POLICY, "targets": targets}
        path = tmp_path / "targets.yaml"
        path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        return path
    return _make


@pytest.fixture
def demo_session(make_config, tmp_path):
    from acf import open_target
    cfg = make_config({"demo": {
        "connector": str(ROOT / "connectors" / "demo"),
        "settings": {"base_url": "https://demo.vendor.example", "simulated": True,
                     "state_file": str(tmp_path / "vendor.json")},
        "auth": {"type": "none"},
        "scope": {"managed_groups": ["AppPilot-Managed", "Finance-Apps"]}}})
    return open_target(cfg, "demo")
