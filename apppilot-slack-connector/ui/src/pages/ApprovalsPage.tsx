import { Fragment, useCallback, useEffect, useState, type FormEvent } from "react";
import { useOutletContext } from "react-router-dom";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Play,
  RefreshCw,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  approvals as fetchApprovalsApi,
  approve as postApproveApi,
  capabilities as fetchCapabilitiesApi,
  denyApproval as postDenyApi,
  executeApproval as postExecuteApi,
  formatLocalDateTime,
  run as postRunApi,
  type ApprovalRequest,
  type Capability,
  type CapabilityInputSchema,
  type RunResponse,
} from "../api";
import {
  ACCESS_HEADER_TOOLTIP,
  AccessBadge,
  HeaderWithTooltip,
  RISK_HEADER_TOOLTIP,
  RiskBadge,
  StatusBadge,
} from "../components/Badges";
import { ErrorBanner } from "../components/ErrorBanner";
import type { ShellOutletContext } from "../components/Shell";

interface OpenModeTokenState {
  requestId: string;
  capability: string;
  requester: string;
  inputs: Record<string, unknown> | null;
  token: string;
  message: string;
}

export function ApprovalsPage() {
  const { activeTarget, meData, refreshTick, refreshAll } =
    useOutletContext<ShellOutletContext>();
  const [approvalsMap, setApprovalsMap] = useState<
    Record<string, ApprovalRequest>
  >({});
  const [caps, setCaps] = useState<Capability[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [expandedRows, setExpandedRows] = useState<Set<string>>(new Set());

  const [busyId, setBusyId] = useState<string | null>(null);
  const [actionBanner, setActionBanner] = useState<string | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [runResult, setRunResult] = useState<RunResponse | null>(null);
  const [denyTarget, setDenyTarget] = useState<{
    id: string;
    req: ApprovalRequest;
  } | null>(null);

  // Open-mode fallback only (when server runs without keys and returns a non-null token)
  const [openApproveTarget, setOpenApproveTarget] = useState<{
    id: string;
    req: ApprovalRequest;
  } | null>(null);
  const [openApprover, setOpenApprover] = useState("");
  const [openMfa, setOpenMfa] = useState(true);
  const [openTokenState, setOpenTokenState] =
    useState<OpenModeTokenState | null>(null);
  const [copied, setCopied] = useState(false);
  const [tokenInputs, setTokenInputs] = useState<
    Record<string, string | boolean>
  >({});

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [appMap, capList] = await Promise.all([
        fetchApprovalsApi(activeTarget || undefined),
        fetchCapabilitiesApi(activeTarget || undefined),
      ]);
      setApprovalsMap(appMap);
      setCaps(capList);
      setError(null);
    } catch (err) {
      setApprovalsMap({});
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [activeTarget]);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchApprovalsApi(activeTarget || undefined),
      fetchCapabilitiesApi(activeTarget || undefined),
    ])
      .then(([appMap, capList]) => {
        if (!active) return;
        setApprovalsMap(appMap);
        setCaps(capList);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setApprovalsMap({});
        setError(err);
      });
    return () => {
      active = false;
    };
  }, [activeTarget, refreshTick]);

  const toggleExpand = (id: string) => {
    setExpandedRows((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleApproveDirect = async (id: string, req: ApprovalRequest) => {
    // In open mode (no server keys), ask for approver name; in key mode send {} directly.
    if (meData?.role === "open") {
      setOpenApproveTarget({ id, req });
      setOpenApprover("");
      setOpenMfa(true);
      setActionError(null);
      return;
    }

    setBusyId(id);
    setActionError(null);
    setActionBanner(null);
    setRunResult(null);
    try {
      const res = await postApproveApi(id, {
        target: activeTarget || undefined,
      });
      if (res.token) {
        setOpenTokenState({
          requestId: id,
          capability: req.capability,
          requester: req.requester,
          inputs: req.inputs,
          token: res.token,
          message: res.message,
        });
      } else {
        const who = res.requester || req.requester;
        setActionBanner(`Approved. ${who} can now run it.`);
      }
      await loadData();
      refreshAll();
    } catch (err) {
      setActionError(err);
    } finally {
      setBusyId(null);
    }
  };

  const handleOpenApproveSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!openApproveTarget) return;
    const trimmed = openApprover.trim();
    if (!trimmed) {
      setActionError(new Error("Approver name is required."));
      return;
    }
    if (
      trimmed.toLowerCase() === openApproveTarget.req.requester.toLowerCase()
    ) {
      setActionError(
        new Error("Approver cannot be the same person as the requester.")
      );
      return;
    }

    const { id, req } = openApproveTarget;
    setBusyId(id);
    setActionError(null);
    try {
      const res = await postApproveApi(id, {
        approver: trimmed,
        mfa: openMfa,
        target: activeTarget || undefined,
      });
      setOpenApproveTarget(null);
      if (res.complete && res.token) {
        const initial: Record<string, string | boolean> = {};
        for (const [k, v] of Object.entries(req.inputs ?? {})) {
          initial[k] = typeof v === "boolean" ? v : String(v ?? "");
        }
        setTokenInputs(initial);
        setOpenTokenState({
          requestId: id,
          capability: req.capability,
          requester: req.requester,
          inputs: req.inputs,
          token: res.token,
          message: res.message,
        });
        setCopied(false);
      } else {
        setActionBanner(`Approved. ${req.requester} can now run it.`);
      }
      await loadData();
      refreshAll();
    } catch (err) {
      setActionError(err);
    } finally {
      setBusyId(null);
    }
  };

  const handleConfirmDeny = async () => {
    if (!denyTarget) return;
    const { id } = denyTarget;
    setBusyId(id);
    setActionError(null);
    setActionBanner(null);
    setRunResult(null);
    try {
      await postDenyApi(id, { target: activeTarget || undefined });
      setDenyTarget(null);
      setActionBanner("Denied. Nothing was changed.");
      await loadData();
      refreshAll();
    } catch (err) {
      setDenyTarget(null);
      setActionError(err);
    } finally {
      setBusyId(null);
    }
  };

  const handleRunNow = async (id: string) => {
    setBusyId(id);
    setActionError(null);
    setActionBanner(null);
    try {
      const res = await postExecuteApi(id, {
        target: activeTarget || undefined,
        requester: meData?.name || undefined,
      });
      setRunResult(res);
      await loadData();
      refreshAll();
    } catch (err) {
      setActionError(err);
    } finally {
      setBusyId(null);
    }
  };

  const handleCopyToken = async () => {
    if (!openTokenState) return;
    try {
      await navigator.clipboard.writeText(openTokenState.token);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  const handleOpenFallbackRun = async () => {
    if (!openTokenState) return;
    const cap = caps.find((c) => c.name === openTokenState.capability);
    const typedInputs: Record<string, string | boolean | number> = {};

    if (openTokenState.inputs) {
      for (const [k, v] of Object.entries(openTokenState.inputs)) {
        if (
          typeof v === "string" ||
          typeof v === "boolean" ||
          typeof v === "number"
        ) {
          typedInputs[k] = v;
        }
      }
    } else if (cap) {
      for (const [key, schema] of Object.entries(cap.inputs ?? {})) {
        const raw = tokenInputs[key];
        if (schema.type === "boolean") {
          if (typeof raw === "boolean") typedInputs[key] = raw;
        } else if (schema.type === "integer") {
          const t = String(raw ?? "").trim();
          if (t !== "") typedInputs[key] = Number.parseInt(t, 10);
        } else {
          const t = String(raw ?? "").trim();
          if (t !== "") typedInputs[key] = t;
        }
      }
    }

    setBusyId(openTokenState.requestId);
    setActionError(null);
    try {
      const res = await postRunApi({
        capability: openTokenState.capability,
        inputs: typedInputs,
        apply: true,
        requester: openTokenState.requester,
        token: openTokenState.token,
        target: activeTarget || undefined,
      });
      setRunResult(res);
      setOpenTokenState(null);
      await loadData();
      refreshAll();
    } catch (err) {
      setActionError(err);
    } finally {
      setBusyId(null);
    }
  };

  const entries = Object.entries(approvalsMap)
    .filter(([, req]) => !req.used)
    .sort(([, a], [, b]) => b.created - a.created);

  const openCap = openTokenState
    ? caps.find((c) => c.name === openTokenState.capability)
    : undefined;

  return (
    <div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "16px",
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
          Approvals
        </h1>

        <button
          type="button"
          className="btn-secondary"
          onClick={loadData}
          disabled={loading}
        >
          <RefreshCw size={14} />
          <span>Refresh</span>
        </button>
      </div>

      {Boolean(error) && <ErrorBanner error={error} />}
      {Boolean(actionError) && <ErrorBanner error={actionError} />}

      {actionBanner && (
        <div
          role="status"
          style={{
            marginBottom: "16px",
            padding: "12px 16px",
            borderRadius: "var(--radius-card)",
            backgroundColor: "var(--badge-green-bg)",
            color: "var(--badge-green-text)",
            fontSize: "13px",
            fontWeight: 600,
          }}
        >
          {actionBanner}
        </div>
      )}

      {/* Open-mode fallback only (when server returns a non-null token) */}
      {openTokenState && (
        <div
          className="card"
          style={{
            marginBottom: "18px",
            borderColor: "#86efac",
            backgroundColor: "#f0fdf4",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "12px",
              marginBottom: "8px",
            }}
          >
            <div
              style={{
                fontSize: "14px",
                fontWeight: 600,
                color: "var(--badge-green-text)",
              }}
            >
              Approval token issued for{" "}
              <code className="font-mono-code">{openTokenState.requestId}</code>
            </div>
            <span
              style={{
                fontSize: "12px",
                fontWeight: 500,
                color: "var(--badge-green-text)",
              }}
            >
              single use, expires in 30 minutes
            </span>
          </div>

          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "8px",
              marginBottom: "12px",
              flexWrap: "wrap",
            }}
          >
            <code
              className="font-mono-code"
              style={{
                padding: "6px 10px",
                borderRadius: "6px",
                backgroundColor: "var(--bg-surface)",
                border: "1px solid #bbf7d0",
                fontSize: "13px",
              }}
            >
              {openTokenState.token}
            </code>
            <button
              type="button"
              className="btn-secondary"
              style={{ height: "32px" }}
              onClick={handleCopyToken}
            >
              {copied ? <Check size={14} /> : <Copy size={14} />}
              <span>{copied ? "Copied" : "Copy"}</span>
            </button>
          </div>

          {!openTokenState.inputs &&
            openCap &&
            Object.keys(openCap.inputs ?? {}).length > 0 && (
              <div style={{ marginBottom: "12px" }}>
                {Object.entries(openCap.inputs ?? {}).map(
                  ([key, schema]: [string, CapabilityInputSchema]) => (
                    <div key={key} style={{ marginBottom: "8px" }}>
                      <label
                        htmlFor={`open-token-input-${key}`}
                        style={{
                          display: "block",
                          fontSize: "12px",
                          fontWeight: 600,
                          marginBottom: "4px",
                        }}
                      >
                        <span className="font-mono-code">{key}</span>
                      </label>
                      <input
                        id={`open-token-input-${key}`}
                        type={schema.type === "integer" ? "number" : "text"}
                        value={String(tokenInputs[key] ?? "")}
                        onChange={(e) =>
                          setTokenInputs((prev) => ({
                            ...prev,
                            [key]: e.target.value,
                          }))
                        }
                        style={{
                          width: "100%",
                          maxWidth: "360px",
                          height: "34px",
                          padding: "0 10px",
                          borderRadius: "var(--radius-md)",
                          border: "1px solid var(--border-strong)",
                          fontSize: "13px",
                        }}
                      />
                    </div>
                  )
                )}
              </div>
            )}

          <button
            type="button"
            className="btn-primary"
            disabled={busyId === openTokenState.requestId}
            onClick={handleOpenFallbackRun}
            style={{ backgroundColor: "#166534" }}
          >
            <Play size={14} />
            <span>Run with token</span>
          </button>
        </div>
      )}

      {runResult && (
        <div className="card" style={{ marginBottom: "18px" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "8px",
              marginBottom: "8px",
            }}
          >
            <StatusBadge status={runResult.status} />
            <span className="font-mono-code" style={{ fontSize: "13px" }}>
              {runResult.capability}
            </span>
            <span style={{ fontSize: "13px", color: "var(--text-secondary)" }}>
              {runResult.message}
            </span>
          </div>
          {runResult.plan && (
            <pre
              className="font-mono-code"
              style={{
                margin: "8px 0 0 0",
                padding: "10px",
                borderRadius: "6px",
                backgroundColor: "var(--bg-page)",
                border: "1px solid var(--border-default)",
                fontSize: "12px",
                overflowX: "auto",
              }}
            >
              {JSON.stringify(runResult.plan, null, 2)}
            </pre>
          )}
        </div>
      )}

      {!error && (
        <div className="card" style={{ padding: 0, overflow: "hidden" }}>
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Request</th>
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
                  <th>What</th>
                  <th>Requested by</th>
                  <th>Created</th>
                  <th>State</th>
                  <th style={{ textAlign: "right" }}>Action</th>
                </tr>
              </thead>
              <tbody>
                {entries.map(([id, req]) => {
                  const capMeta = caps.find((c) => c.name === req.capability);
                  const hasInputs =
                    req.inputs !== null && Object.keys(req.inputs).length > 0;
                  const isExpanded = expandedRows.has(id);

                  const isRequester = Boolean(
                    meData?.name && req.requester === meData.name
                  );
                  const canApproveRow = Boolean(
                    meData?.can.approve &&
                      req.state === "waiting" &&
                      req.requester !== meData?.name
                  );
                  const canRunNow = Boolean(
                    isRequester && req.state === "approved"
                  );
                  const waitingForOwner = Boolean(
                    isRequester && req.state === "waiting"
                  );

                  return (
                    <Fragment key={id}>
                      <tr>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <div
                            style={{
                              display: "inline-flex",
                              alignItems: "center",
                              gap: "6px",
                            }}
                          >
                            {hasInputs && (
                              <button
                                type="button"
                                onClick={() => toggleExpand(id)}
                                aria-expanded={isExpanded}
                                aria-label={`Toggle inputs for ${id}`}
                                style={{
                                  border: "none",
                                  background: "transparent",
                                  padding: "2px",
                                  cursor: "pointer",
                                  color: "var(--text-muted)",
                                  display: "inline-flex",
                                }}
                              >
                                {isExpanded ? (
                                  <ChevronDown size={14} />
                                ) : (
                                  <ChevronRight size={14} />
                                )}
                              </button>
                            )}
                            <span className="font-mono-code">{id}</span>
                          </div>
                        </td>
                        <td
                          className="font-mono-code"
                          style={{ whiteSpace: "nowrap" }}
                        >
                          {req.capability}
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          {capMeta ? <AccessBadge tier={capMeta.tier} /> : "-"}
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          {capMeta ? <RiskBadge risk={capMeta.risk} /> : "-"}
                        </td>
                        <td
                          style={{
                            color: "var(--text-secondary)",
                            maxWidth: "300px",
                          }}
                        >
                          {req.summary}
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>{req.requester}</td>
                        <td
                          style={{
                            color: "var(--text-muted)",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {formatLocalDateTime(req.created)}
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <div
                            style={{
                              display: "inline-flex",
                              alignItems: "center",
                              gap: "6px",
                              flexWrap: "wrap",
                            }}
                          >
                            {req.state === "approved" ? (
                              <span className="badge badge-green">Approved</span>
                            ) : req.state === "denied" ? (
                              <span className="badge badge-red">Denied</span>
                            ) : (
                              <span className="badge badge-amber">
                                Waiting for owner
                              </span>
                            )}
                            {req.slack?.enabled &&
                              (req.slack.error ? (
                                <span
                                  className="badge badge-amber"
                                  title={req.slack.error}
                                >
                                  Slack error
                                </span>
                              ) : req.slack.notified ? (
                                <span className="badge badge-green">
                                  Sent to Slack
                                </span>
                              ) : null)}
                          </div>
                        </td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                          {canApproveRow ? (
                            <div
                              style={{
                                display: "inline-flex",
                                alignItems: "center",
                                gap: "6px",
                              }}
                            >
                              <button
                                type="button"
                                className="btn-primary"
                                style={{ height: "30px", padding: "0 10px", fontSize: "12px" }}
                                disabled={busyId === id}
                                onClick={() => handleApproveDirect(id, req)}
                              >
                                <ShieldCheck size={14} />
                                <span>
                                  {busyId === id ? "Approving…" : "Approve"}
                                </span>
                              </button>
                              <button
                                type="button"
                                className="btn-secondary"
                                style={{
                                  height: "30px",
                                  padding: "0 10px",
                                  fontSize: "12px",
                                  color: "var(--badge-red-text)",
                                  borderColor: "var(--border-pause)",
                                }}
                                disabled={busyId === id}
                                onClick={() => setDenyTarget({ id, req })}
                              >
                                <X size={14} />
                                <span>Deny</span>
                              </button>
                            </div>
                          ) : canRunNow ? (
                            <button
                              type="button"
                              className="btn-primary"
                              style={{
                                height: "30px",
                                padding: "0 10px",
                                fontSize: "12px",
                                backgroundColor: "#166534",
                              }}
                              disabled={busyId === id}
                              onClick={() => handleRunNow(id)}
                            >
                              <Play size={13} />
                              <span>
                                {busyId === id ? "Running…" : "Run now"}
                              </span>
                            </button>
                          ) : waitingForOwner ? (
                            <span
                              style={{
                                fontSize: "12px",
                                color: "var(--text-muted)",
                              }}
                            >
                              Waiting for the owner
                            </span>
                          ) : (
                            <span style={{ color: "var(--text-muted)" }}>-</span>
                          )}
                        </td>
                      </tr>
                      {hasInputs && isExpanded && (
                        <tr>
                          <td
                            colSpan={9}
                            style={{
                              backgroundColor: "var(--bg-page)",
                              padding: "10px 24px",
                            }}
                          >
                            <div
                              style={{
                                display: "flex",
                                flexWrap: "wrap",
                                gap: "16px",
                                fontSize: "12px",
                              }}
                            >
                              {Object.entries(req.inputs ?? {}).map(([k, v]) => (
                                <div key={k}>
                                  <span style={{ color: "var(--text-muted)" }}>
                                    {k}:{" "}
                                  </span>
                                  <code className="font-mono-code">
                                    {String(v)}
                                  </code>
                                </div>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
                {entries.length === 0 && (
                  <tr>
                    <td colSpan={9} style={{ color: "var(--text-muted)" }}>
                      No pending approval requests.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Deny confirmation dialog */}
      {denyTarget && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            backgroundColor: "rgba(17, 24, 39, 0.45)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "16px",
            zIndex: 50,
          }}
          onClick={() => setDenyTarget(null)}
        >
          <div
            className="card"
            style={{ width: "100%", maxWidth: "420px", padding: "24px" }}
            onClick={(e) => e.stopPropagation()}
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="deny-dialog-title"
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                marginBottom: "10px",
              }}
            >
              <h2
                id="deny-dialog-title"
                style={{ margin: 0, fontSize: "16px", fontWeight: 600 }}
              >
                Deny request
              </h2>
              <button
                type="button"
                onClick={() => setDenyTarget(null)}
                aria-label="Close"
                style={{
                  border: "none",
                  background: "transparent",
                  color: "var(--text-muted)",
                  cursor: "pointer",
                }}
              >
                <X size={18} />
              </button>
            </div>
            <p
              style={{
                margin: "0 0 16px 0",
                fontSize: "13px",
                color: "var(--text-secondary)",
                lineHeight: 1.5,
              }}
            >
              Deny <code className="font-mono-code">{denyTarget.id}</code> (
              {denyTarget.req.summary}) requested by{" "}
              <strong>{denyTarget.req.requester}</strong>? Nothing will be
              changed.
            </p>
            <div
              style={{
                display: "flex",
                justifyContent: "flex-end",
                gap: "8px",
              }}
            >
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setDenyTarget(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn-primary"
                style={{ backgroundColor: "#dc2626" }}
                disabled={busyId === denyTarget.id}
                onClick={handleConfirmDeny}
              >
                {busyId === denyTarget.id ? "Denying…" : "Confirm deny"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Open-mode approve modal fallback */}
      {openApproveTarget && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            backgroundColor: "rgba(17, 24, 39, 0.45)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "16px",
            zIndex: 50,
          }}
          onClick={() => setOpenApproveTarget(null)}
        >
          <div
            className="card"
            style={{ width: "100%", maxWidth: "420px", padding: "24px" }}
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-labelledby="open-approve-title"
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                marginBottom: "12px",
              }}
            >
              <h2
                id="open-approve-title"
                style={{ margin: 0, fontSize: "16px", fontWeight: 600 }}
              >
                Approve request
              </h2>
              <button
                type="button"
                onClick={() => setOpenApproveTarget(null)}
                aria-label="Close"
                style={{
                  border: "none",
                  background: "transparent",
                  color: "var(--text-muted)",
                  cursor: "pointer",
                }}
              >
                <X size={18} />
              </button>
            </div>
            <form onSubmit={handleOpenApproveSubmit}>
              <div style={{ marginBottom: "12px" }}>
                <label
                  htmlFor="open-approver-name"
                  style={{
                    display: "block",
                    fontSize: "13px",
                    fontWeight: 600,
                    marginBottom: "4px",
                  }}
                >
                  Approver name (must differ from{" "}
                  {openApproveTarget.req.requester})
                </label>
                <input
                  id="open-approver-name"
                  type="text"
                  required
                  autoFocus
                  value={openApprover}
                  onChange={(e) => setOpenApprover(e.target.value)}
                  style={{
                    width: "100%",
                    height: "36px",
                    padding: "0 10px",
                    borderRadius: "var(--radius-md)",
                    border: "1px solid var(--border-strong)",
                    fontSize: "13px",
                  }}
                />
              </div>
              <label
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  fontSize: "13px",
                  marginBottom: "16px",
                }}
              >
                <input
                  type="checkbox"
                  checked={openMfa}
                  onChange={(e) => setOpenMfa(e.target.checked)}
                />
                <span>MFA completed</span>
              </label>
              <div
                style={{
                  display: "flex",
                  justifyContent: "flex-end",
                  gap: "8px",
                }}
              >
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => setOpenApproveTarget(null)}
                >
                  Cancel
                </button>
                <button type="submit" className="btn-primary">
                  Approve
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
