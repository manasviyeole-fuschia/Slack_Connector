import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { Plus, RefreshCw } from "lucide-react";
import {
  matrix as fetchMatrixApi,
  type MatrixResponse,
  type MatrixTargetRow,
} from "../api";
import { ErrorBanner } from "../components/ErrorBanner";
import type { ShellOutletContext } from "../components/Shell";
import { SlackIcon } from "../components/SlackIcon";

const NOT_AVAILABLE_TIP = "Not available in this POC";

export function EstatePage() {
  const navigate = useNavigate();
  const { targetsList, refreshTick } = useOutletContext<ShellOutletContext>();
  const [matrixData, setMatrixData] = useState<MatrixResponse | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [scopeFilter, setScopeFilter] = useState<string>("__ALL__");
  const [selectedRows, setSelectedRows] = useState<Set<string>>(new Set());

  const loadMatrix = async () => {
    setLoading(true);
    try {
      const res = await fetchMatrixApi();
      setMatrixData(res);
      setError(null);
    } catch (err) {
      setMatrixData(null);
      setError(err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    fetchMatrixApi()
      .then((res) => {
        if (!active) return;
        setMatrixData(res);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setMatrixData(null);
        setError(err);
      });
    return () => {
      active = false;
    };
  }, [refreshTick]);

  const allMatrixTargets: MatrixTargetRow[] = useMemo(
    () => matrixData?.targets ?? [],
    [matrixData]
  );

  const totalConnectors =
    targetsList.length > 0 ? targetsList.length : allMatrixTargets.length;

  const filteredTargets = useMemo(() => {
    if (scopeFilter === "__ALL__") return allMatrixTargets;
    return allMatrixTargets.filter((t) => t.target === scopeFilter);
  }, [allMatrixTargets, scopeFilter]);

  const reachable = useMemo(
    () => filteredTargets.filter((t) => t.ok),
    [filteredTargets]
  );
  const unreachable = useMemo(
    () => filteredTargets.filter((t) => !t.ok),
    [filteredTargets]
  );

  // Across all reachable targets in the estate, how many required scopes differ?
  const { totalScopesCount, differingGrantsCount } = useMemo(() => {
    const allReachable = allMatrixTargets.filter((t) => t.ok);
    const scopeSet = new Set<string>();
    for (const row of allReachable) {
      for (const s of row.required) scopeSet.add(s);
    }
    const scopes = Array.from(scopeSet).sort();
    let differ = 0;
    if (allReachable.length > 1) {
      for (const s of scopes) {
        const hasCount = allReachable.filter((r) =>
          r.granted?.includes(s)
        ).length;
        if (hasCount > 0 && hasCount < allReachable.length) {
          differ += 1;
        }
      }
    }
    return { totalScopesCount: scopes.length, differingGrantsCount: differ };
  }, [allMatrixTargets]);

  const permissionRows = useMemo(() => {
    const scopeSet = new Set<string>();
    for (const row of reachable) {
      for (const s of row.required) scopeSet.add(s);
    }
    const scopes = Array.from(scopeSet).sort();
    const n = reachable.length;

    return scopes.map((scope) => {
      const grantedIn = reachable.filter((r) => r.granted?.includes(scope));
      const missingIn = reachable.filter((r) => !r.granted?.includes(scope));
      const majority =
        n > 0 && grantedIn.length > n / 2 ? "Granted" : "Not granted";
      const where =
        grantedIn.length === n ? `in all ${n}` : `in ${grantedIn.length} of ${n}`;
      const exceptions =
        missingIn.length === 0
          ? "-"
          : `Except: not granted in ${missingIn.map((r) => r.target).join(", ")}`;
      return { key: scope, label: scope, majority, where, exceptions };
    });
  }, [reachable]);

  const ceilingRow = useMemo(() => {
    const n = reachable.length;
    if (n === 0) return null;
    const counts = new Map<string, number>();
    for (const r of reachable) {
      const c = r.ceiling ?? "Unknown";
      counts.set(c, (counts.get(c) ?? 0) + 1);
    }
    let majorityCeiling = "";
    let maxCount = -1;
    for (const [c, cnt] of counts.entries()) {
      if (cnt > maxCount) {
        maxCount = cnt;
        majorityCeiling = c;
      }
    }
    const where =
      maxCount === n ? `in all ${n}` : `in ${maxCount} of ${n}`;
    const diffTargets = reachable.filter(
      (r) => (r.ceiling ?? "Unknown") !== majorityCeiling
    );
    const exceptions =
      diffTargets.length === 0
        ? "-"
        : `Except: ${diffTargets
            .map((r) => `${r.ceiling ?? "Unknown"} in ${r.target}`)
            .join(", ")}`;
    return {
      key: "__CEILING__",
      label: "Ceiling",
      majority: majorityCeiling,
      where,
      exceptions,
    };
  }, [reachable]);

  const toggleRow = (key: string) => {
    setSelectedRows((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  return (
    <div>
      {/* Header */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "16px",
          marginBottom: "18px",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
          <SlackIcon size={22} />
          <h1
            style={{
              margin: 0,
              fontSize: "20px",
              fontWeight: 700,
              color: "var(--text-primary)",
            }}
          >
            {`Slack - ${totalConnectors} connector${totalConnectors === 1 ? "" : "s"}`}
          </h1>
          {differingGrantsCount > 0 && (
            <span className="badge badge-amber">
              {`${differingGrantsCount} of ${totalScopesCount} grants differ`}
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          <button
            type="button"
            className="btn-secondary"
            onClick={loadMatrix}
            disabled={loading}
          >
            <RefreshCw size={14} />
            <span>Refresh</span>
          </button>
          <Link to="/connectors/new" className="btn-primary">
            <Plus size={15} />
            <span>Add a connector</span>
          </Link>
        </div>
      </div>

      {Boolean(error) && <ErrorBanner error={error} />}

      {!error && (
        <>
          {/* Estate Tiles Card */}
          <div className="card" style={{ marginBottom: "18px" }}>
            <div
              style={{
                fontSize: "14px",
                fontWeight: 600,
                color: "var(--text-primary)",
                marginBottom: "12px",
              }}
            >
              Estate
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
                gap: "12px",
              }}
            >
              {allMatrixTargets.map((row) => {
                const grantedCount = row.granted?.length ?? 0;
                const requiredCount = row.required.length;
                const isIncomplete = row.ok && grantedCount < requiredCount;

                return (
                  <button
                    key={row.target}
                    type="button"
                    onClick={() =>
                      navigate(`/connectors/slack/${encodeURIComponent(row.target)}`)
                    }
                    style={{
                      textAlign: "left",
                      padding: "14px 16px",
                      borderRadius: "var(--radius-md)",
                      border: "1px solid var(--border-default)",
                      backgroundColor: "var(--bg-surface)",
                      cursor: "pointer",
                      display: "flex",
                      flexDirection: "column",
                      gap: "10px",
                      transition: "border-color 0.12s ease, background-color 0.12s ease",
                    }}
                  >
                    <div
                      className="font-mono-code"
                      style={{
                        fontSize: "13px",
                        fontWeight: 600,
                        color: "var(--text-primary)",
                      }}
                    >
                      {row.target}
                    </div>

                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: "8px",
                      }}
                    >
                      {row.backend ? (
                        <span className="badge badge-grey">
                          {row.backend === "live" ? "Live" : "Simulated"}
                        </span>
                      ) : (
                        <span className="badge badge-grey">Unknown</span>
                      )}

                      {!row.ok ? (
                        <span
                          className="badge badge-red"
                          title={row.error ?? "Target check failed"}
                        >
                          error
                        </span>
                      ) : isIncomplete ? (
                        <span className="badge badge-red">
                          {`${grantedCount} of ${requiredCount}`}
                        </span>
                      ) : (
                        <span
                          style={{
                            fontSize: "12px",
                            fontWeight: 600,
                            color: "var(--text-secondary)",
                          }}
                        >
                          {`${grantedCount} of ${requiredCount}`}
                        </span>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Orgs and workspaces filter */}
          <div style={{ marginBottom: "14px" }}>
            <label
              htmlFor="estate-workspace-filter"
              style={{
                display: "block",
                fontSize: "12px",
                color: "var(--text-muted)",
                marginBottom: "6px",
              }}
            >
              Orgs and workspaces
            </label>
            <select
              id="estate-workspace-filter"
              value={scopeFilter}
              onChange={(e) => setScopeFilter(e.target.value)}
              style={{
                height: "36px",
                minWidth: "190px",
                padding: "0 12px",
                borderRadius: "var(--radius-md)",
                border: "1px solid var(--border-default)",
                backgroundColor: "var(--bg-surface)",
                fontSize: "13px",
                color: "var(--text-primary)",
                cursor: "pointer",
              }}
            >
              <option value="__ALL__">
                {`All ${allMatrixTargets.length}`}
              </option>
              {allMatrixTargets.map((row) => (
                <option key={row.target} value={row.target}>
                  {row.target}
                </option>
              ))}
            </select>
          </div>

          {/* Permission Matrix Table Card */}
          <div className="card" style={{ padding: 0, overflow: "hidden" }}>
            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th style={{ width: "40px" }}>
                      <span className="sr-only">Select</span>
                    </th>
                    <th>Permission</th>
                    <th>Majority</th>
                    <th>Where</th>
                    <th>Exceptions</th>
                  </tr>
                </thead>
                <tbody>
                  {permissionRows.map((row) => (
                    <tr key={row.key}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Select ${row.label}`}
                          checked={selectedRows.has(row.key)}
                          onChange={() => toggleRow(row.key)}
                        />
                      </td>
                      <td className="font-mono-code">{row.label}</td>
                      <td>{row.majority}</td>
                      <td>{row.where}</td>
                      <td style={{ color: "var(--text-secondary)" }}>
                        {row.exceptions}
                      </td>
                    </tr>
                  ))}

                  {ceilingRow && (
                    <tr key={ceilingRow.key}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label="Select Ceiling"
                          checked={selectedRows.has(ceilingRow.key)}
                          onChange={() => toggleRow(ceilingRow.key)}
                        />
                      </td>
                      <td style={{ fontWeight: 600 }}>{ceilingRow.label}</td>
                      <td>{ceilingRow.majority}</td>
                      <td>{ceilingRow.where}</td>
                      <td style={{ color: "var(--text-secondary)" }}>
                        {ceilingRow.exceptions}
                      </td>
                    </tr>
                  )}

                  {permissionRows.length === 0 && !ceilingRow && (
                    <tr>
                      <td colSpan={5} style={{ color: "var(--text-muted)" }}>
                        No reachable targets to compare.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            {unreachable.length > 0 && (
              <div
                style={{
                  padding: "10px 16px",
                  borderTop: "1px solid var(--border-default)",
                  backgroundColor: "var(--bg-pause)",
                  fontSize: "12px",
                  color: "var(--badge-red-text)",
                }}
              >
                {unreachable.map((u) => (
                  <div key={u.target}>
                    {`Could not check: ${u.target} (${u.error ?? "unknown error"})`}
                  </div>
                ))}
              </div>
            )}

            <div
              style={{
                padding: "12px 16px",
                borderTop: "1px solid var(--border-default)",
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "12px",
              }}
            >
              <span style={{ fontSize: "13px", color: "var(--text-muted)" }}>
                {`${selectedRows.size} rows selected`}
              </span>
              <div style={{ display: "flex", gap: "8px" }}>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled
                  title={NOT_AVAILABLE_TIP}
                >
                  Apply ceiling to selected
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled
                  title={NOT_AVAILABLE_TIP}
                >
                  Apply rate budget
                </button>
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
