"""Policy: deterministic rules that decide whether a planned change may run.

The model never makes this decision, and nothing an agent sends can change it.
Checks run in a fixed order; the first failure wins; every result has a reason.
"""
from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from ..errors import ManifestError
from ..manifest import TIER_RANK, CapabilitySpec
from ..model import Plan

ALLOW, DRY_RUN_ONLY, NEEDS_APPROVAL, DENY = "allow", "dry_run_only", "needs_approval", "deny"


@dataclass
class Decision:
    outcome: str
    reason: str
    tier: str

    def to_dict(self) -> dict[str, str]:
        return {"outcome": self.outcome, "reason": self.reason, "tier": self.tier}


@dataclass
class Policy:
    mode: str = "dry_run_only"                       # dry_run_only | live
    kill_switch: bool = False
    protected_names: list[str] = field(default_factory=list)
    protected_patterns: list[str] = field(default_factory=list)
    tier_overrides: dict[str, str] = field(default_factory=dict)
    max_writes_per_hour: int = 20
    max_targets_per_action: int = 10
    approval_ttl_minutes: int = 30
    two_person: list[str] = field(default_factory=list)
    disabled_capabilities: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Policy":
        data = data or {}
        prot = data.get("protected") or {}
        limits = data.get("limits") or {}
        appr = data.get("approvals") or {}
        mode = data.get("mode", "dry_run_only")
        if mode not in ("dry_run_only", "live"):
            raise ManifestError("policy.mode must be dry_run_only or live")
        return cls(mode=mode, kill_switch=bool(data.get("kill_switch", False)),
                   protected_names=[str(n).lower() for n in prot.get("names", [])],
                   protected_patterns=[str(p).lower() for p in prot.get("patterns", [])],
                   tier_overrides=dict(data.get("tier_overrides") or {}),
                   max_writes_per_hour=int(limits.get("max_writes_per_hour", 20)),
                   max_targets_per_action=int(limits.get("max_targets_per_action", 10)),
                   approval_ttl_minutes=int(appr.get("ttl_minutes", 30)),
                   two_person=list(appr.get("two_person", [])),
                   disabled_capabilities=list(data.get("disabled_capabilities", [])))

    def effective_tier(self, spec: CapabilitySpec) -> str:
        override = self.tier_overrides.get(spec.name)
        if override is None:
            return spec.tier
        if override not in TIER_RANK:
            raise ManifestError(f"tier override for {spec.name} is not a tier")
        if TIER_RANK[override] < TIER_RANK[spec.tier]:
            raise ManifestError(f"tier override for {spec.name} may only make it stricter")
        return override

    def is_protected(self, *values: str | None) -> bool:
        for value in values:
            if not value:
                continue
            v = value.lower()
            if v in self.protected_names:
                return True
            if any(fnmatch.fnmatchcase(v, p) for p in self.protected_patterns):
                return True
        return False


class PolicyEngine:
    def __init__(self, policy: Policy, audit):
        self.policy = policy
        self.audit = audit

    def writes_last_hour(self, connector_id: str) -> int:
        return self.audit.count_since("write_applied", timedelta(hours=1), connector=connector_id)

    def decide(self, spec: CapabilitySpec, plan: Plan, connector) -> Decision:
        p = self.policy
        tier = p.effective_tier(spec)
        if p.kill_switch:
            return Decision(DENY, "kill switch is on: all writes are stopped", tier)
        if spec.name in p.disabled_capabilities:
            return Decision(DENY, "capability is disabled for this tenant", tier)
        if tier == "never":
            return Decision(DENY, "capability is tiered 'never'", tier)
        if not plan.targets:
            return Decision(DENY, "plan names no targets, so scope cannot be checked", tier)
        if len(plan.targets) > p.max_targets_per_action:
            return Decision(DENY, f"plan touches {len(plan.targets)} objects; limit is "
                                  f"{p.max_targets_per_action}", tier)
        for ref in plan.targets:
            if p.is_protected(ref.name, ref.id):
                return Decision(DENY, f"{ref.type} '{ref.name or ref.id}' is protected", tier)
            if not connector.in_scope(ref):
                return Decision(DENY, f"{ref.type} '{ref.name or ref.id}' is outside the managed scope", tier)
        if self.writes_last_hour(connector.manifest.id) >= p.max_writes_per_hour:
            return Decision(DENY, "hourly write limit reached", tier)
        if p.mode == "dry_run_only":
            return Decision(DRY_RUN_ONLY, "tenant is in dry-run-only mode", tier)
        if tier == "approval":
            return Decision(NEEDS_APPROVAL, "tier 'approval' needs a person to approve", tier)
        return Decision(ALLOW, "within scope and limits", tier)
