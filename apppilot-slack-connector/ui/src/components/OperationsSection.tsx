import { useCallback, useEffect, useState } from "react";
import { ChevronDown, RefreshCw } from "lucide-react";
import {
  formatLocalDateTime,
  operations as fetchOperationsApi,
  type Operation,
} from "../api";
import {
  ACCESS_HEADER_TOOLTIP,
  AccessBadge,
  HeaderWithTooltip,
  RISK_HEADER_TOOLTIP,
  RiskBadge,
  StatusBadge,
} from "./Badges";
import { ErrorBanner } from "./ErrorBanner";

export function OperationsSection({
  target,
  refreshTick,
  compact = false,
}: {
  target?: string;
  refreshTick?: number;
  compact?: boolean;
}) {
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [items, setItems] = useState<Operation[]>([]);
  const [availableStatuses, setAvailableStatuses] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(
    async (selectedStatus: string) => {
      setLoading(true);
      try {
        const normalized =
          selectedStatus && selectedStatus !== "All" ? selectedStatus : undefined;
        const [filtered, allItems] = await Promise.all([
          fetchOperationsApi({ status: normalized, target }),
          normalized ? fetchOperationsApi({ target }) : Promise.resolve(null),
        ]);
        setItems(filtered);
        const source = allItems ?? filtered;
        setAvailableStatuses(
          Array.from(new Set(source.map((op) => op.status).filter(Boolean)))
        );
        setError(null);
      } catch (err) {
        setItems([]);
        setError(err);
      } finally {
        setLoading(false);
      }
    },
    [target]
  );

  useEffect(() => {
    let active = true;
    const normalized =
      statusFilter && statusFilter !== "All" ? statusFilter : undefined;
    Promise.all([
      fetchOperationsApi({ status: normalized, target }),
      normalized ? fetchOperationsApi({ target }) : Promise.resolve(null),
    ])
      .then(([filtered, allItems]) => {
        if (!active) return;
        setItems(filtered);
        const source = allItems ?? filtered;
        setAvailableStatuses(
          Array.from(new Set(source.map((op) => op.status).filter(Boolean)))
        );
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setItems([]);
        setError(err);
      });
    return () => {
      active = false;
    };
  }, [statusFilter, target, refreshTick]);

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
            Operations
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
            Operations
          </h1>
        )}

        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          <div style={{ position: "relative" }}>
            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              style={{
                appearance: "none",
                WebkitAppearance: "none",
                height: "36px",
                minWidth: "180px",
                backgroundColor: "var(--bg-surface)",
                border: "1px solid var(--border-default)",
                borderRadius: "var(--radius-md)",
                padding: "0 32px 0 12px",
                fontSize: "13px",
                color:
                  statusFilter === ""
                    ? "var(--text-muted)"
                    : "var(--text-primary)",
                cursor: "pointer",
              }}
            >
              <option value="" disabled hidden>
                Status
              </option>
              <option value="All">All</option>
              {availableStatuses.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
            <ChevronDown
              size={15}
              style={{
                position: "absolute",
                right: "10px",
                top: "50%",
                transform: "translateY(-50%)",
                color: "var(--text-muted)",
                pointerEvents: "none",
              }}
            />
          </div>

          <button
            type="button"
            className="btn-secondary"
            onClick={() => load(statusFilter)}
            disabled={loading}
          >
            <RefreshCw size={14} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {Boolean(error) && <ErrorBanner error={error} />}

      {!error && (
        <div className="card" style={{ padding: "0", overflow: "hidden" }}>
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Operation</th>
                  <th>Capability</th>
                  <th>
                    <HeaderWithTooltip
                      label="Access"
                      tooltip={ACCESS_HEADER_TOOLTIP}
                    />
                  </th>
                  <th>
                    <HeaderWithTooltip
                      label="Risk"
                      tooltip={RISK_HEADER_TOOLTIP}
                    />
                  </th>
                  <th>Status</th>
                  <th>Requested by</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {items.map((op) => (
                  <tr key={op.id}>
                    <td className="font-mono-code" style={{ whiteSpace: "nowrap" }}>
                      {op.id}
                    </td>
                    <td className="font-mono-code" style={{ whiteSpace: "nowrap" }}>
                      {op.capability}
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <AccessBadge tier={op.tier} />
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <RiskBadge risk={op.risk} />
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
                {items.length === 0 && (
                  <tr>
                    <td colSpan={7} style={{ color: "var(--text-muted)" }}>
                      No operations found.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
