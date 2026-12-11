"""ACF v2 features merged from the team's connector diagram: registry, credential broker,
async jobs, event sources, outbound agent, canonical error codes, declarative mappings,
golden files, crash/error matrices, contract drift and synthetic data."""
import json
import shutil
from pathlib import Path

import httpx
import pytest
import yaml

from acf import open_target
from acf.agent import Agent
from acf.credentials import CredentialBroker, VaultKVProvider
from acf.errors import ACFError, ManifestError, TransportError
from acf.mapping import Mapper
from acf.registry import Registry
from acf.runtime import AuditLog, StaticSecrets
from acf.testing.chaos import crash_matrix, error_matrix
from acf.testing.contract import check_shapes, record_shapes
from acf.testing.synth import people

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ registry
def test_registry_lock_and_tamper_detection(tmp_path):
    shutil.copytree(ROOT / "connectors" / "demo", tmp_path / "connectors" / "demo")
    reg = Registry(tmp_path)
    entries = reg.lock()
    assert entries["demo"]["version"] == "1.0.0" and len(entries["demo"]["sha256"]) == 64
    assert reg.verify(tmp_path / "connectors" / "demo")["phase"] == "poc"
    code = tmp_path / "connectors" / "demo" / "connector.py"
    code.write_text(code.read_text() + "\n# unreviewed change\n")
    with pytest.raises(ACFError, match="changed since it was registered"):
        reg.verify(tmp_path / "connectors" / "demo")


def test_enforced_registry_blocks_unregistered_connector(tmp_path):
    shutil.copytree(ROOT / "connectors" / "demo", tmp_path / "connectors" / "demo")
    cfg = {"enforce_registry": True, "state_dir": str(tmp_path / "s"),
           "targets": {"demo": {"connector": "connectors/demo", "auth": {"type": "none"},
                                "settings": {"base_url": "https://demo.vendor.example", "simulated": True}}}}
    (tmp_path / "targets.yaml").write_text(yaml.safe_dump(cfg))
    with pytest.raises(ACFError, match="registry"):
        open_target(tmp_path / "targets.yaml", "demo")
    Registry(tmp_path).lock()
    assert open_target(tmp_path / "targets.yaml", "demo").connector.manifest.id == "demo"


# ------------------------------------------------------------------ credential broker
def test_broker_only_issues_named_secrets_and_audits_names(tmp_path):
    audit = AuditLog(tmp_path / "a.jsonl")
    broker = CredentialBroker(StaticSecrets({"A_TOKEN": "va", "B_TOKEN": "vb"}), "acme", {"A_TOKEN"}, audit)
    assert broker.get("A_TOKEN") == "va" and broker.get("A_TOKEN") == "va"
    with pytest.raises(ACFError, match="not allowed"):
        broker.get("B_TOKEN")
    log = (tmp_path / "a.jsonl").read_text()
    assert "va" not in log and log.count("secret_issued") == 1 and "A_TOKEN" in log


def test_vault_kv_provider_paths_per_tenant():
    seen = []

    def handler(r):
        seen.append((r.url.path, r.headers["X-Vault-Token"]))
        return httpx.Response(200, json={"data": {"data": {"value": "s3cret"}}})
    vault = VaultKVProvider("https://vault.corp.example", "secret", "apppilot", "vt-1",
                            transport=httpx.MockTransport(handler))
    broker = CredentialBroker(vault, "acme-prod", {"OKTA_PRIVATE_KEY"})
    assert broker.get("OKTA_PRIVATE_KEY") == "s3cret"
    assert seen == [("/v1/secret/data/apppilot/acme-prod/OKTA_PRIVATE_KEY", "vt-1")]


# ------------------------------------------------------------------ async jobs
def test_async_bulk_job_runs_to_completion(demo_session):
    s = demo_session
    args = {"group": "Finance-Apps", "accounts": "tom.ng@demo.example,sam.cole@demo.example"}
    started = s.executor.run("bulk_add_to_group", args, requester="t", apply=True)
    assert started.status == "running" and started.extra["job_id"].startswith("job-")
    job_id = started.extra["job_id"]
    assert s.executor.poll(job_id).status == "running"          # vendor still working
    done = s.executor.poll(job_id)
    assert done.status == "applied", done.message
    assert s.executor.poll(job_id).status == "applied"           # terminal state is sticky
    assert s.jobs.get(job_id)["polls"] == 2
    members = s.executor.run("list_group_members", {"group": "Finance-Apps"}, requester="t").data
    assert {"tom.ng@demo.example", "sam.cole@demo.example"} <= {m["email"] for m in members}


def test_async_job_deadline(demo_session, monkeypatch):
    s = demo_session
    started = s.executor.run("bulk_add_to_group", {"group": "Finance-Apps", "accounts": "tom.ng@demo.example"},
                             requester="t", apply=True)
    monkeypatch.setattr("acf.runtime.executor.time.time", lambda: 9e12)
    res = s.executor.poll(started.extra["job_id"])
    assert res.status == "failed" and "timed out" in res.message


# ------------------------------------------------------------------ agent (outbound-only)
class MemoryQueue:
    def __init__(self, jobs):
        self.jobs, self.results = list(jobs), {}

    def next(self):
        return self.jobs.pop(0) if self.jobs else None

    def complete(self, job_id, result):
        self.results[job_id] = result


def test_agent_runs_jobs_only_for_its_own_targets(tmp_path, make_config):
    cfg = make_config({"demo": {"connector": str(ROOT / "connectors" / "demo"),
                                "settings": {"base_url": "https://demo.vendor.example", "simulated": True,
                                             "state_file": str(tmp_path / "v.json")},
                                "auth": {"type": "none"},
                                "scope": {"managed_groups": ["Finance-Apps", "AppPilot-Managed"]}}})
    q = MemoryQueue([
        {"id": "1", "target": "demo", "capability": "list_accounts", "inputs": {}},
        {"id": "2", "target": "prod-okta", "capability": "list_accounts"},
        {"id": "3", "target": "demo", "capability": "add_to_group", "policy": {"mode": "live"}},
        {"id": "4", "target": "demo", "capability": "add_to_group", "apply": True,
         "inputs": {"account": "tom.ng@demo.example", "group": "Finance-Apps"}},
    ])
    agent = Agent(str(cfg), q, {"demo"})
    while agent.run_once():
        pass
    assert q.results["1"]["status"] == "ok"
    assert q.results["2"]["status"] == "denied" and "not served" in q.results["2"]["message"]
    assert q.results["3"]["status"] == "denied" and "unknown job fields" in q.results["3"]["message"]
    assert q.results["4"]["status"] == "applied" and "data" not in q.results["4"].get("plan", {})


# ------------------------------------------------------------------ canonical errors, mappings, test kit
def test_transport_errors_carry_canonical_codes():
    assert TransportError("x", 404).code == "not_found"
    assert TransportError("x", 429).code == "throttled"
    assert TransportError("x", 503).code == "unavailable"
    assert TransportError("x", 409).code == "conflict"


def test_mapping_file_is_validated(tmp_path):
    class Fake:
        def cid(self, v):
            return f"x:y:{v}"
    for bad, msg in [({"Banana": {"id": {"from": "a"}}}, "canonical"),
                     ({"Account": {"username": {"from": "a"}}}, "must map 'id'"),
                     ({"Account": {"id": {"from": "a"}, "colour": {"from": "b"}}}, "not a field"),
                     ({"Account": {"id": {"from": "a", "transform": "nope"}}}, "unknown transform")]:
        (tmp_path / "m.yaml").write_text(yaml.safe_dump(bad))
        with pytest.raises(ManifestError, match=msg):
            Mapper.load(tmp_path / "m.yaml", Fake())


def test_crash_and_error_matrix_on_demo(demo_session):
    crash = crash_matrix(demo_session, "add_to_group", {"account": "tom.ng@demo.example", "group": "Finance-Apps"})
    assert crash.passed, crash.render()
    errors = error_matrix(demo_session, "add_to_group",
                          {"account": "sam.cole@demo.example", "group": "Finance-Apps"})
    assert errors.passed, errors.render()


def test_contract_drift_detection(demo_session, tmp_path):
    samples = {"get_account": {"account": "priya.shah@demo.example"}}
    record_shapes(demo_session, samples, tmp_path)
    shapes = json.loads((tmp_path / "fixtures" / "contract_shapes.json").read_text())
    shapes["get_account"].append("legacyField")
    (tmp_path / "fixtures" / "contract_shapes.json").write_text(json.dumps(shapes))
    report = check_shapes(demo_session, samples, tmp_path)
    assert report["get_account"]["missing"] == ["legacyField"]


def test_synthetic_people_are_deterministic_and_messy():
    a, b = people(500, seed=3), people(500, seed=3)
    assert a == b and len({p.login for p in a}) == 500
    assert any(not (p.first + p.last).isascii() for p in a) and any(p.email is None for p in a)
    assert any(not p.enabled for p in a) and any((p.days_since_login or 0) > 90 for p in a)


def test_unexpected_vendor_exception_is_classified_not_raised(demo_session, monkeypatch):
    def broken(**kw):
        raise ZeroDivisionError("secret detail")
    monkeypatch.setattr(demo_session.connector, "list_accounts", broken)
    res = demo_session.executor.run("list_accounts", {}, requester="t")
    assert res.status == "failed" and res.extra["error_code"] == "internal" and "secret" not in res.message
