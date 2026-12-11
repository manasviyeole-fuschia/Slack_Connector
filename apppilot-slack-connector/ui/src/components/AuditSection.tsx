import { useCallback, useEffect, useState } from "react";
import { CircleAlert, CircleCheck, RefreshCw } from "lucide-react";
import {
  audit as fetchAuditApi,
  formatLocalDateTime,
  type AuditResponse,
} from "../api";
import { ErrorBanner } from "./ErrorBanner";

export function AuditSection({
  target,
  refreshTick,
  compact = false,
}: {
  target?: string;
  refreshTick?: number;
  compact?: boolean;
}) {
  const [auditData, setAuditData] = useState<AuditResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const handleRefresh = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchAuditApi(50, target);
      setAuditData(res);
      setError(null);
    } catch (err) {
      setAuditData(null);
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [target]);

  useEffect(() => {
    let active = true;
    fetchAuditApi(50, target)
      .then((res) => {
        if (!active) return;
        setAuditData(res);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setAuditData(null);
        setError(err);
      });
    return () => {
      active = false;
    };
  }, [target, refreshTick]);

  return (
    <div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "12px",
          marginBottom: "16px",
        }}
      >
        {compact ? (
          <h2
            style={{
              margin: 0,
              fontSize: "16px",
              fontWeight: 600,
              color: "var(--text-primary)",
            }}
          >
            Audit log
          </h2>
        ) : (
          <h1
            style={{
              margin: 0,
              fontSize: "22px",
              fontWeight: 700,
              color: "var(--text-primary)",
            }}
          >
            Audit
          </h1>
        )}

        <button
          type="button"
          className="btn-secondary"
          onClick={handleRefresh}
          disabled={loading}
        >
          <RefreshCw size={14} />
          <span>Refresh</span>
        </button>
      </div>

      {Boolean(error) && <ErrorBanner error={error} />}

      {auditData && (
        <>
          <div
            role="status"
            style={{
              backgroundColor: auditData.verified
                ? "var(--badge-green-bg)"
                : "var(--badge-red-bg)",
              borderRadius: "var(--radius-card)",
              padding: "14px 18px",
              marginBottom: "16px",
              display: "flex",
              alignItems: "center",
              gap: "10px",
              color: auditData.verified
                ? "var(--badge-green-text)"
                : "var(--badge-red-text)",
              fontSize: "13px",
              fontWeight: 600,
            }}
          >
            {auditData.verified ? (
              <CircleCheck size={18} />
            ) : (
              <CircleAlert size={18} />
            )}
            <span>
              {auditData.verified
                ? "Hash chain verified."
                : `Hash chain verification FAILED${auditData.broken_at_line !== null ? ` (broken at line ${auditData.broken_at_line})` : ""}.`}
            </span>
          </div>

          <div className="card" style={{ padding: "0", overflow: "hidden" }}>
            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Actor</th>
                    <th>Event</th>
                    <th>Capability</th>
                    <th>Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {auditData.entries.map((entry, idx) => {
                    const actor = entry.requester ?? entry.approver ?? "-";
                    return (
                      <tr key={`${entry.time}-${entry.event}-${idx}`}>
                        <td
                          style={{
                            color: "var(--text-muted)",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {formatLocalDateTime(entry.time)}
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>{actor}</td>
                        <td
                          className="font-mono-code"
                          style={{ whiteSpace: "nowrap" }}
                        >
                          {entry.event}
                        </td>
                        <td
                          className="font-mono-code"
                          style={{ whiteSpace: "nowrap" }}
                        >
                          {entry.capability ?? "-"}
                        </td>
                        <td style={{ verticalAlign: "top" }}>
                          <details>
                            <summary
                              className="font-mono-code"
                              style={{
                                cursor: "pointer",
                                color: "var(--color-primary)",
                                fontSize: "12px",
                                userSelect: "none",
                              }}
                            >
                              JSON
                            </summary>
                            <pre
                              className="font-mono-code"
                              style={{
                                margin: "8px 0 0 0",
                                padding: "8px",
                                borderRadius: "6px",
                                backgroundColor: "var(--bg-page)",
                                border: "1px solid var(--border-default)",
                                fontSize: "12px",
                                maxWidth: "520px",
                                overflowX: "auto",
                              }}
                            >
                              {JSON.stringify(entry, null, 2)}
                            </pre>
                          </details>
                        </td>
                      </tr>
                    );
                  })}
                  {auditData.entries.length === 0 && (
                    <tr>
                      <td colSpan={5} style={{ color: "var(--text-muted)" }}>
                        No audit entries.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
