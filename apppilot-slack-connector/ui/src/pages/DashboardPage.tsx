import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import {
  formatLocalDateTime,
  operations as fetchOperationsApi,
  status as fetchStatusApi,
  type Operation,
  type StatusResponse,
} from "../api";
import { StatusBadge } from "../components/Badges";
import { ErrorBanner } from "../components/ErrorBanner";
import type { ShellOutletContext } from "../components/Shell";

export function DashboardPage() {
  const { activeTarget, refreshTick } = useOutletContext<ShellOutletContext>();
  const [statusData, setStatusData] = useState<StatusResponse | null>(null);
  const [statusError, setStatusError] = useState<unknown>(null);
  const [recentOps, setRecentOps] = useState<Operation[]>([]);
  const [opsError, setOpsError] = useState<unknown>(null);

  useEffect(() => {
    let active = true;
    fetchStatusApi(activeTarget || undefined)
      .then((res) => {
        if (!active) return;
        setStatusData(res);
        setStatusError(null);
      })
      .catch((err) => {
        if (!active) return;
        setStatusData(null);
        setStatusError(err);
      });

    fetchOperationsApi({ limit: 10, target: activeTarget || undefined })
      .then((ops) => {
        if (!active) return;
        setRecentOps(ops.slice(0, 10));
        setOpsError(null);
      })
      .catch((err) => {
        if (!active) return;
        setRecentOps([]);
        setOpsError(err);
      });

    return () => {
      active = false;
    };
  }, [activeTarget, refreshTick]);

  const cardLabelStyle: React.CSSProperties = {
    fontSize: "11px",
    fontWeight: 600,
    letterSpacing: "0.05em",
    textTransform: "uppercase",
    color: "var(--text-muted)",
    marginBottom: "8px",
  };

  const cardValueStyle: React.CSSProperties = {
    fontSize: "20px",
    fontWeight: 700,
    lineHeight: 1.2,
    marginBottom: "6px",
  };

  const cardSubtitleStyle: React.CSSProperties = {
    fontSize: "13px",
    color: "var(--text-secondary)",
    lineHeight: 1.4,
  };

  const breakdownEntries = statusData
    ? Object.entries(statusData.operations.by_status)
    : [];
  const operationsBreakdown =
    breakdownEntries.length > 0
      ? breakdownEntries.map(([k, v]) => `${v} ${k}`).join(" · ")
      : "No operations recorded";

  const isLivePolicy = statusData?.policy_mode === "live";

  return (
    <div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          marginBottom: "18px",
        }}
      >
        <h1
          style={{
            margin: 0,
            fontSize: "22px",
            fontWeight: 700,
            color: "var(--text-primary)",
          }}
        >
          Dashboard
        </h1>
        {activeTarget && (
          <Link
            to={`/connectors/slack/${encodeURIComponent(activeTarget)}`}
            className="btn-secondary"
          >
            Open connector overview
          </Link>
        )}
      </div>

      {Boolean(statusError) && <ErrorBanner error={statusError} />}

      {statusData && (
        <>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
              gap: "16px",
              marginBottom: "18px",
            }}
          >
            {/* 1. CONNECTOR */}
            <div className="card">
              <div style={cardLabelStyle}>CONNECTOR</div>
              <div style={{ ...cardValueStyle, color: "var(--badge-green-text)" }}>
                Online
              </div>
              <div style={cardSubtitleStyle}>
                {`${statusData.backend} · ${statusData.connector.id} · ${statusData.connector.capabilities} capabilities`}
              </div>
            </div>

            {/* 2. SLACK CONNECTION */}
            <div className="card">
              <div style={cardLabelStyle}>SLACK CONNECTION</div>
              <div
                style={{
                  ...cardValueStyle,
                  color: statusData.connection.ok
                    ? "var(--badge-green-text)"
                    : "var(--badge-red-text)",
                  fontSize: statusData.connection.ok ? "20px" : "15px",
                }}
              >
                {statusData.connection.ok
                  ? "READY"
                  : statusData.connection.error}
              </div>
              <div style={cardSubtitleStyle}>
                {`Team ${statusData.workspace.team_id ?? "-"}`}
              </div>
            </div>

            {/* 3. POLICY */}
            <div
              className="card"
              style={
                isLivePolicy
                  ? {
                      backgroundColor: "var(--badge-amber-bg)",
                      borderColor: "#fcd34d",
                    }
                  : undefined
              }
            >
              <div style={cardLabelStyle}>POLICY</div>
              <div
                style={{
                  ...cardValueStyle,
                  color: isLivePolicy
                    ? "var(--badge-amber-text)"
                    : "var(--badge-green-text)",
                }}
              >
                {statusData.policy_mode}
              </div>
              <div
                style={{
                  ...cardSubtitleStyle,
                  color: isLivePolicy
                    ? "var(--badge-amber-text)"
                    : "var(--text-secondary)",
                  fontWeight: isLivePolicy ? 500 : 400,
                }}
              >
                {isLivePolicy
                  ? "Warning: apply mode writes to target"
                  : `Target ${statusData.target}`}
              </div>
            </div>

            {/* 4. PENDING APPROVALS */}
            <div className="card">
              <div style={cardLabelStyle}>PENDING APPROVALS</div>
              <div
                style={{
                  ...cardValueStyle,
                  color:
                    statusData.pending_approvals > 0
                      ? "var(--badge-amber-text)"
                      : "var(--badge-green-text)",
                }}
              >
                {statusData.pending_approvals}
              </div>
              <div style={cardSubtitleStyle}>
                {statusData.pending_approvals === 0 ? (
                  "None waiting"
                ) : (
                  <Link
                    to="/approvals"
                    style={{
                      color: "var(--color-primary)",
                      textDecoration: "underline",
                    }}
                  >
                    Review pending approvals
                  </Link>
                )}
              </div>
            </div>

            {/* 5. AUDIT CHAIN */}
            <div className="card">
              <div style={cardLabelStyle}>AUDIT CHAIN</div>
              <div
                style={{
                  ...cardValueStyle,
                  color: statusData.audit.verified
                    ? "var(--badge-green-text)"
                    : "var(--badge-red-text)",
                  marginBottom: 0,
                }}
              >
                {statusData.audit.verified
                  ? "Verified"
                  : `Broken at line ${statusData.audit.broken_at_line ?? "?"}`}
              </div>
            </div>

            {/* 6. OPERATIONS */}
            <div className="card">
              <div style={cardLabelStyle}>OPERATIONS</div>
              <div style={{ ...cardValueStyle, color: "var(--text-primary)" }}>
                {statusData.operations.total}
              </div>
              <div style={cardSubtitleStyle}>{operationsBreakdown}</div>
            </div>
          </div>

          <section className="card" style={{ padding: 0, overflow: "hidden" }}>
            <div
              style={{
                padding: "16px 20px 10px 20px",
                fontSize: "14px",
                fontWeight: 600,
                color: "var(--text-primary)",
              }}
            >
              Recent activity
            </div>

            {Boolean(opsError) && (
              <div style={{ padding: "0 20px 16px 20px" }}>
                <ErrorBanner error={opsError} />
              </div>
            )}

            {!opsError && (
              <div style={{ overflowX: "auto" }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Operation</th>
                      <th>Capability</th>
                      <th>Status</th>
                      <th>Requested by</th>
                      <th>Created</th>
                    </tr>
                  </thead>
                  <tbody>
                    {recentOps.map((op) => (
                      <tr key={op.id}>
                        <td
                          className="font-mono-code"
                          style={{ whiteSpace: "nowrap" }}
                        >
                          {op.id}
                        </td>
                        <td
                          className="font-mono-code"
                          style={{ whiteSpace: "nowrap" }}
                        >
                          {op.capability}
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <StatusBadge status={op.status} />
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          {op.requested_by || "-"}
                        </td>
                        <td
                          style={{
                            color: "var(--text-muted)",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {formatLocalDateTime(op.created)}
                        </td>
                      </tr>
                    ))}
                    {recentOps.length === 0 && (
                      <tr>
                        <td colSpan={5} style={{ color: "var(--text-muted)" }}>
                          No recent operations.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
