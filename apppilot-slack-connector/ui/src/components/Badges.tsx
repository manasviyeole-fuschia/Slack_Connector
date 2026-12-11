import { HelpCircle } from "lucide-react";
import type { CapabilityKind } from "../api";

export const ACCESS_HEADER_TOOLTIP =
  "How much oversight the action needs before it runs.";
export const RISK_HEADER_TOOLTIP =
  "Derived from the access tier: read is low, operator is medium, needs approval is high.";

export function HeaderWithTooltip({
  label,
  tooltip,
}: {
  label: string;
  tooltip: string;
}) {
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: "4px",
      }}
    >
      <span>{label}</span>
      <span
        title={tooltip}
        aria-label={`${label}: ${tooltip}`}
        tabIndex={0}
        style={{
          display: "inline-flex",
          alignItems: "center",
          color: "var(--text-faint)",
          cursor: "help",
        }}
      >
        <HelpCircle size={13} />
      </span>
    </span>
  );
}

export function KindBadge({ kind }: { kind: CapabilityKind | string }) {
  const cls = kind === "write" ? "badge badge-blue" : "badge badge-grey";
  return <span className={cls}>{kind}</span>;
}

export function AccessBadge({ tier }: { tier: string }) {
  if (tier === "read") {
    return <span className="badge badge-grey">Read only</span>;
  }
  if (tier === "operator") {
    return <span className="badge badge-blue">Operator</span>;
  }
  if (tier === "approval") {
    return <span className="badge badge-red">Needs approval</span>;
  }
  return <span className="badge badge-grey">{tier || "-"}</span>;
}

export function RiskBadge({ risk }: { risk: string }) {
  if (risk === "low") {
    return <span className="badge badge-green">Low</span>;
  }
  if (risk === "medium") {
    return <span className="badge badge-amber">Medium</span>;
  }
  if (risk === "high") {
    return <span className="badge badge-red">High</span>;
  }
  return <span className="badge badge-grey">{risk || "-"}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  let cls = "badge badge-grey";
  if (
    status === "completed" ||
    status === "applied" ||
    status === "write_applied" ||
    status === "ok" ||
    status === "verified" ||
    status === "approved" ||
    status === "success" ||
    status === "Success" ||
    status === "Healthy" ||
    status === "Verified"
  ) {
    cls = "badge badge-green";
  } else if (
    status === "pending_approval" ||
    status === "needs_approval" ||
    status === "approval_requested" ||
    status === "Degraded" ||
    status === "Denied" ||
    status === "denied" ||
    status === "Unknown"
  ) {
    cls = "badge badge-amber";
  } else if (status === "running") {
    cls = "badge badge-blue";
  } else if (status === "Simulated" || status === "Live") {
    cls = "badge badge-grey";
  } else if (
    status === "failed" ||
    status === "write_failed" ||
    status === "read_failed" ||
    status === "rejected" ||
    status === "rolled_back" ||
    status === "Failed" ||
    status === "Unreachable"
  ) {
    cls = "badge badge-red";
  }
  return <span className={cls}>{status}</span>;
}
