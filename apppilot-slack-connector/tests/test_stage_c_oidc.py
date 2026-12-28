"""Stage (c) unit checks & confirmation that SSO is disabled by default per change of direction."""
from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from acf.errors import ACFError
from api.auth import sanitize_return_to
from api.server import Registry, make_handler

ROOT = Path(__file__).resolve().parents[1]


def _make_cfg(tmp_path: Path) -> Path:
    import yaml

    cfg = {
        "state_dir": str(tmp_path / "state"),
        "policy": {"mode": "live", "limits": {"max_writes_per_hour": 50, "max_targets_per_action": 10}},
        "targets": {
            "slack-sandbox": {
                "connector": str(ROOT / "connectors" / "slack"),
                "settings": {
                    "team_id": "T0ACME",
                    "simulated": True,
                    "state_file": str(tmp_path / "sim.json"),
                },
                "auth": {"type": "none"},
                "scope": {"managed_groups": ["finance-team"], "account_domains": ["alias.id"]},
                "policy": {"mode": "live"},
            }
        },
    }
    p = tmp_path / "targets.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return p


def _req(port: int, method: str, path: str) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8")
    conn.close()
    return resp.status, (json.loads(raw) if raw else {})


def test_sanitize_return_to_rejects_external_redirects():
    assert sanitize_return_to("/approvals?tab=1") == "/approvals?tab=1"
    assert sanitize_return_to("/") == "/"
    for bad in ("https://evil.test/cb", "//evil.test", "/\\evil.test", "javascript:alert(1)", "http://localhost:9999"):
        assert sanitize_return_to(bad, strict=False) == "/"
        with pytest.raises(ACFError):
            sanitize_return_to(bad, strict=True)


def test_sso_is_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("ACF_OPERATOR_KEY", raising=False)
    monkeypatch.delenv("ACF_OWNER_KEY", raising=False)
    monkeypatch.delenv("ACF_APPROVER_KEY", raising=False)
    reg = Registry(_make_cfg(tmp_path), "slack-sandbox")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        code, cfg = _req(port, "GET", "/api/auth/config")
        assert code == 200
        assert cfg["mode"] == "key"
        assert cfg["sso_enabled"] is False
        assert cfg["configured"] is False
        assert "ACF_OPERATOR_KEY" in cfg["missing"]

        code_cb, cb = _req(port, "GET", "/api/auth/callback?code=abc&state=xyz")
        assert code_cb == 404
        assert cb["code"] == "sso_disabled"
    finally:
        httpd.shutdown()
        httpd.server_close()
