import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useOutletContext, useParams } from "react-router-dom";
import {
  Check,
  PauseCircle,
  RefreshCw,
  X,
} from "lucide-react";
import {
  capabilities as fetchCapabilitiesApi,
  getHostFromUrl,
  operations as fetchOperationsApi,
  overview as fetchOverviewApi,
  pause as postPauseApi,
  run as postRunApi,
  formatLocalTimeHHMM,
  type Capability,
  type Operation,
  type OverviewResponse,
} from "../api";
import { AuditSection } from "../components/AuditSection";
import {
  ACCESS_HEADER_TOOLTIP,
  AccessBadge,
  HeaderWithTooltip,
  KindBadge,
  RISK_HEADER_TOOLTIP,
  RiskBadge,
  StatusBadge,
} from "../components/Badges";
import { ErrorBanner } from "../components/ErrorBanner";
import { OperationsSection } from "../components/OperationsSection";
import { RolePermissionsBanner } from "../components/RolePermissionsBanner";
import { RunCapabilityModal } from "../components/RunCapabilityModal";
import type { ShellOutletContext } from "../components/Shell";
import { SlackIcon } from "../components/SlackIcon";

type TabId =
  | "overview"
  | "sign-in"
  | "permissions"
  | "data"
  | "activity"
  | "settings";

const TABS: {
  id: string;
  label: string;
  disabled?: boolean;
  badge?: string;
}[] = [
  { id: "overview", label: "Overview" },
  { id: "sign-in", label: "Sign-in" },
  { id: "permissions", label: "Permissions" },
  { id: "data", label: "Data" },
  { id: "activity", label: "Activity" },
  { id: "guardrails", label: "Guardrails", disabled: true, badge: "Separate spec" },
  {
    id: "vendor-updates",
    label: "Vendor updates",
    disabled: true,
    badge: "Separate spec",
  },
  { id: "settings", label: "Settings" },
];

function formatRelativeAge(ageSeconds: number | null): string {
  if (ageSeconds === null || ageSeconds === undefined) {
    return "no reads yet";
  }
  const s = Math.max(0, Math.round(ageSeconds));
  if (s < 60) return `${s} s ago`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} hr ago`;
  const d = Math.round(h / 24);
  return `${d} d ago`;
}

function shortFreshness(freshness: string): string {
  if (!freshness) return "-";
  if (freshness.toLowerCase().startsWith("live")) return "Live";
  return freshness;
}

function formatResultLabel(result: Operation["result"]): string {
  if (result === "success") return "Success";
  if (result === "failed") return "Failed";
  if (result === "denied") return "Denied";
  return "Pending";
}

export function ConnectorOverviewPage() {
  const { target: paramTarget, tab: paramTab } = useParams<{
    target: string;
    tab?: string;
  }>();
  const navigate = useNavigate();
  const {
    activeTarget,
    meData,
    refreshTick,
    refreshAll,
  } = useOutletContext<ShellOutletContext>();

  const currentTarget = paramTarget || activeTarget;
  const activeTab: TabId =
    paramTab === "sign-in" ||
    paramTab === "permissions" ||
    paramTab === "data" ||
    paramTab === "activity" ||
    paramTab === "settings"
      ? paramTab
      : "overview";

  const [ov, setOv] = useState<OverviewResponse | null>(null);
  const [ovError, setOvError] = useState<unknown>(null);
  const [recentOps, setRecentOps] = useState<Operation[]>([]);
  const [opsError, setOpsError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  // Grant kit modal
  const [grantKitOpen, setGrantKitOpen] = useState(false);

  // Pause all writes state
  const [pauseBusy, setPauseBusy] = useState(false);
  const [pauseError, setPauseError] = useState<string | null>(null);
  const [confirmResumeOpen, setConfirmResumeOpen] = useState(false);

  // Permissions tab
  const [caps, setCaps] = useState<Capability[]>([]);
  const [capsError, setCapsError] = useState<unknown>(null);
  const [runModalCap, setRunModalCap] = useState<Capability | null>(null);

  // Data tab
  const [accountsData, setAccountsData] = useState<Record<string, unknown>[]>([]);
  const [accountsErr, setAccountsErr] = useState<unknown>(null);
  const [accountsLoading, setAccountsLoading] = useState(false);
  const [groupsData, setGroupsData] = useState<Record<string, unknown>[]>([]);
  const [groupsErr, setGroupsErr] = useState<unknown>(null);
  const [groupsLoading, setGroupsLoading] = useState(false);

  const fetchOverviewQuiet = useCallback(async () => {
    if (!currentTarget) return;
    try {
      const [ovRes, opsRes] = await Promise.all([
        fetchOverviewApi(currentTarget),
        fetchOperationsApi({ terminal: true, limit: 10, target: currentTarget }),
      ]);
      setOv(ovRes);
      setOvError(null);
      setRecentOps(opsRes);
      setOpsError(null);
    } catch (err) {
      setOvError(err);
      setOpsError(err);
    }
  }, [currentTarget]);

  const loadOverviewAndOps = useCallback(async () => {
    if (!currentTarget) return;
    setLoading(true);
    try {
      await fetchOverviewQuiet();
    } finally {
      setLoading(false);
    }
  }, [currentTarget, fetchOverviewQuiet]);

  // Initial load + refreshTick + 15-second auto-refresh
  useEffect(() => {
    let active = true;
    const runFetch = () => {
      if (!currentTarget) return;
      Promise.all([
        fetchOverviewApi(currentTarget),
        fetchOperationsApi({ terminal: true, limit: 10, target: currentTarget }),
      ])
        .then(([ovRes, opsRes]) => {
          if (!active) return;
          setOv(ovRes);
          setOvError(null);
          setRecentOps(opsRes);
          setOpsError(null);
        })
        .catch((err) => {
          if (!active) return;
          setOvError(err);
          setOpsError(err);
        });
    };
    runFetch();
    const timer = window.setInterval(runFetch, 15_000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [currentTarget, refreshTick]);

  // Load capabilities when Permissions tab is visited
  useEffect(() => {
    if (activeTab !== "permissions" || !currentTarget) return;
    let active = true;
    fetchCapabilitiesApi(currentTarget)
      .then((list) => {
        if (!active) return;
        setCaps(list);
        setCapsError(null);
      })
      .catch((err) => {
        if (!active) return;
        setCaps([]);
        setCapsError(err);
      });
    return () => {
      active = false;
    };
  }, [activeTab, currentTarget, refreshTick]);

  const meName = meData?.name || undefined;

  const loadAccounts = useCallback(async () => {
    if (!currentTarget) return;
    setAccountsLoading(true);
    setAccountsErr(null);
    try {
      const res = await postRunApi({
        capability: "list_accounts",
        inputs: {},
        apply: false,
        limit: 100,
        requester: meName,
        target: currentTarget,
      });
      if (res.status === "denied" || res.status === "failed") {
        setAccountsData([]);
        setAccountsErr(new Error(res.message));
      } else {
        setAccountsData(Array.isArray(res.data) ? (res.data as Record<string, unknown>[]) : []);
      }
    } catch (err) {
      setAccountsData([]);
      setAccountsErr(err);
    } finally {
      setAccountsLoading(false);
    }
  }, [currentTarget, meName]);

  const loadGroups = useCallback(async () => {
    if (!currentTarget) return;
    setGroupsLoading(true);
    setGroupsErr(null);
    try {
      const res = await postRunApi({
        capability: "list_groups",
        inputs: {},
        apply: false,
        limit: 100,
        requester: meName,
        target: currentTarget,
      });
      if (res.status === "denied" || res.status === "failed") {
        setGroupsData([]);
        setGroupsErr(new Error(res.message));
      } else {
        setGroupsData(Array.isArray(res.data) ? (res.data as Record<string, unknown>[]) : []);
      }
    } catch (err) {
      setGroupsData([]);
      setGroupsErr(err);
    } finally {
      setGroupsLoading(false);
    }
  }, [currentTarget, meName]);

  useEffect(() => {
    if (activeTab !== "data" || !currentTarget) return;
    let active = true;
    postRunApi({
      capability: "list_accounts",
      inputs: {},
      apply: false,
      limit: 100,
      requester: meName,
      target: currentTarget,
    })
      .then((res) => {
        if (!active) return;
        if (res.status === "denied" || res.status === "failed") {
          setAccountsData([]);
          setAccountsErr(new Error(res.message));
        } else {
          setAccountsData(Array.isArray(res.data) ? (res.data as Record<string, unknown>[]) : []);
          setAccountsErr(null);
        }
      })
      .catch((err) => {
        if (!active) return;
        setAccountsData([]);
        setAccountsErr(err);
      });

    postRunApi({
      capability: "list_groups",
      inputs: {},
      apply: false,
      limit: 100,
      requester: meName,
      target: currentTarget,
    })
      .then((res) => {
        if (!active) return;
        if (res.status === "denied" || res.status === "failed") {
          setGroupsData([]);
          setGroupsErr(new Error(res.message));
        } else {
          setGroupsData(Array.isArray(res.data) ? (res.data as Record<string, unknown>[]) : []);
          setGroupsErr(null);
        }
      })
      .catch((err) => {
        if (!active) return;
        setGroupsData([]);
        setGroupsErr(err);
      });

    return () => {
      active = false;
    };
  }, [activeTab, currentTarget, meName, refreshTick]);

  const canPause = meData?.can.pause ?? true;
  const canResume = meData?.can.resume ?? true;
  const toggleDisabled =
    pauseBusy || (ov ? (ov.paused ? !canResume : !canPause) : false);
  const toggleTitle =
    ov?.paused && !canResume ? "Only the owner can resume writes" : undefined;

  const handleTogglePause = async () => {
    if (!ov || toggleDisabled) return;
    setPauseError(null);
    if (!ov.paused) {
      // Turning ON
      setPauseBusy(true);
      try {
        const res = await postPauseApi(true, currentTarget);
        setOv((prev) => (prev ? { ...prev, paused: res.paused } : prev));
        refreshAll();
        await loadOverviewAndOps();
      } catch (err) {
        setPauseError(
          err instanceof Error ? err.message : "Failed to pause writes."
        );
      } finally {
        setPauseBusy(false);
      }
    } else {
      // Turning OFF requires confirmation
      setConfirmResumeOpen(true);
    }
  };

  const handleConfirmResume = async () => {
    setConfirmResumeOpen(false);
    setPauseBusy(true);
    setPauseError(null);
    try {
      const res = await postPauseApi(false, currentTarget);
      setOv((prev) => (prev ? { ...prev, paused: res.paused } : prev));
      refreshAll();
      await loadOverviewAndOps();
    } catch (err) {
      setPauseError(
        err instanceof Error ? err.message : "Failed to resume writes."
      );
    } finally {
      setPauseBusy(false);
    }
  };

  const goTab = (tabId: string) => {
    if (tabId === "overview") {
      navigate(`/connectors/slack/${encodeURIComponent(currentTarget)}`);
    } else {
      navigate(`/connectors/slack/${encodeURIComponent(currentTarget)}/${tabId}`);
    }
  };

  const hostOrWorkspaceName = ov
    ? getHostFromUrl(ov.workspace.url) ||
      ov.workspace.name ||
      ov.workspace.team_id ||
      ov.target
    : currentTarget;

  const grantsBadgeLabel = ov
    ? ov.grants.source === "slack"
      ? "Verified"
      : ov.grants.source === "simulator"
        ? "Simulated"
        : "Unknown"
    : "Unknown";

  const ratePct = Math.min(100, Math.max(0, ov?.rate_budget.percent ?? 0));
  const rateBarColor =
    ratePct > 90
      ? "#dc2626"
      : ratePct > 70
        ? "#d97706"
        : "var(--color-primary)";

  return (
    <div>
      {Boolean(ovError) && <ErrorBanner error={ovError} />}

      {ov && (
        <>
          {/* Header */}
          <div
            style={{
              display: "flex",
              alignItems: "flex-start",
              justifyContent: "space-between",
              gap: "16px",
              marginBottom: "16px",
            }}
          >
            <div style={{ display: "flex", alignItems: "flex-start", gap: "12px" }}>
              <SlackIcon size={24} />
              <div>
                <h1
                  style={{
                    margin: "0 0 4px 0",
                    fontSize: "20px",
                    fontWeight: 700,
                    color: "var(--text-primary)",
                    lineHeight: 1.25,
                  }}
                >
                  {`${ov.title} (${hostOrWorkspaceName})`}
                </h1>
                <div
                  style={{
                    fontSize: "13px",
                    color: "var(--text-muted)",
                    marginBottom: "8px",
                  }}
                >
                  {`Slack · connector v${ov.connector.version} · ${ov.connector.phase.toUpperCase()}`}
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                  <StatusBadge
                    status={ov.backend === "live" ? "Live" : "Simulated"}
                  />
                  <StatusBadge status={ov.health.status} />
                </div>
              </div>
            </div>

            <button
              type="button"
              className="btn-secondary"
              onClick={loadOverviewAndOps}
              disabled={loading}
              style={{ height: "32px", padding: "0 12px", fontSize: "12px" }}
            >
              <RefreshCw size={13} />
              <span>Refresh</span>
            </button>
          </div>

          {/* Segmented Tabs */}
          <div style={{ marginBottom: "8px" }}>
            <div className="segmented-track" role="tablist" aria-label="Connector sections">
              {TABS.map((t) => {
                const isActive = !t.disabled && activeTab === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    role="tab"
                    aria-selected={isActive}
                    aria-disabled={t.disabled ? "true" : undefined}
                    disabled={t.disabled}
                    onClick={() => !t.disabled && goTab(t.id)}
                    className={`segmented-tab${
                      isActive ? " segmented-tab-active" : ""
                    }${t.disabled ? " segmented-tab-disabled" : ""}`}
                    title={
                      t.disabled
                        ? "Separate spec, not covered in this POC"
                        : undefined
                    }
                  >
                    <span>{t.label}</span>
                    {t.badge && (
                      <span
                        className="badge badge-grey"
                        style={{ fontSize: "11px", padding: "1px 6px" }}
                      >
                        {t.badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          <p
            style={{
              margin: "0 0 18px 0",
              fontSize: "12px",
              color: "var(--text-muted)",
            }}
          >
            Separate specs, not covered here: Guardrails (autonomy levels,
            exceptions, approval rules, blast radius) and Vendor feature
            intelligence (vendor updates).
          </p>

          {/* OVERVIEW TAB */}
          {activeTab === "overview" && (
            <>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
                  gap: "16px",
                  marginBottom: "16px",
                }}
              >
                {/* 1. Health */}
                <div className="card">
                  <div
                    style={{
                      fontSize: "14px",
                      fontWeight: 600,
                      color: "var(--text-primary)",
                      marginBottom: "12px",
                    }}
                  >
                    Health
                  </div>
                  <div
                    style={{
                      display: "flex",
                      flexDirection: "column",
                      gap: "6px",
                      fontSize: "13px",
                      color: "var(--text-secondary)",
                    }}
                  >
                    <div>
                      Last successful read:{" "}
                      <strong style={{ fontWeight: 600 }}>
                        {formatRelativeAge(ov.health.last_read_age_s)}
                      </strong>
                    </div>
                    <div>
                      Data freshness:{" "}
                      <strong style={{ fontWeight: 600 }}>
                        {shortFreshness(ov.health.freshness)}
                      </strong>
                    </div>
                    <div>
                      Errors in 24h:{" "}
                      <strong style={{ fontWeight: 600 }}>
                        {ov.health.errors_24h}
                      </strong>
                    </div>
                    {ov.health.error && (
                      <div style={{ color: "var(--badge-red-text)", fontSize: "12px" }}>
                        {ov.health.error}
                      </div>
                    )}
                  </div>
                </div>

                {/* 2. Rate budget */}
                <div className="card">
                  <div
                    style={{
                      fontSize: "14px",
                      fontWeight: 600,
                      color: "var(--text-primary)",
                      marginBottom: "12px",
                    }}
                  >
                    Rate budget
                  </div>
                  <div
                    style={{
                      fontSize: "13px",
                      color: "var(--text-secondary)",
                      marginBottom: "8px",
                    }}
                  >
                    {`App Pilot may write up to ${ov.rate_budget.max_writes_per_hour} times per hour`}
                  </div>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      fontSize: "12px",
                      color: "var(--text-primary)",
                      fontWeight: 600,
                      marginBottom: "6px",
                    }}
                  >
                    <span>{`Using ${ov.rate_budget.percent}% now`}</span>
                    <span style={{ color: "var(--text-muted)", fontWeight: 500 }}>
                      {`${ov.rate_budget.writes_last_hour} of ${ov.rate_budget.max_writes_per_hour} writes`}
                    </span>
                  </div>
                  <div
                    style={{
                      width: "100%",
                      height: "6px",
                      borderRadius: "9999px",
                      backgroundColor: "var(--bg-subtle)",
                      overflow: "hidden",
                      marginBottom: "10px",
                    }}
                  >
                    <div
                      style={{
                        width: `${ratePct}%`,
                        height: "100%",
                        backgroundColor: rateBarColor,
                        borderRadius: "9999px",
                        transition: "width 0.2s ease",
                      }}
                    />
                  </div>
                  <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>
                    {ov.rate_budget.throttled_24h === null
                      ? "Throttling: not counted yet"
                      : `Throttled ${ov.rate_budget.throttled_24h} times in 24h`}
                  </div>
                </div>

                {/* 3. Effective permission */}
                <div className="card">
                  <div
                    style={{
                      fontSize: "14px",
                      fontWeight: 600,
                      color: "var(--text-primary)",
                      marginBottom: "12px",
                    }}
                  >
                    Effective permission
                  </div>
                  <div
                    style={{
                      display: "flex",
                      flexDirection: "column",
                      gap: "6px",
                      fontSize: "13px",
                      color: "var(--text-secondary)",
                    }}
                  >
                    <div>
                      <span style={{ fontWeight: 600 }}>
                        {`Read (${ov.effective_permission.read.length}): `}
                      </span>
                      <span className="font-mono-code" style={{ fontSize: "12px" }}>
                        {ov.effective_permission.read.join(", ") || "-"}
                      </span>
                    </div>
                    <div>
                      <span style={{ fontWeight: 600 }}>
                        {`Change (${ov.effective_permission.change.length}): `}
                      </span>
                      <span className="font-mono-code" style={{ fontSize: "12px" }}>
                        {ov.effective_permission.change.join(", ") || "-"}
                      </span>
                    </div>
                    <div>
                      Ceiling:{" "}
                      <strong style={{ fontWeight: 600 }}>
                        {ov.effective_permission.ceiling}
                      </strong>
                    </div>
                    <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>
                      {`Policy mode: ${ov.effective_permission.policy_mode}`}
                    </div>
                  </div>
                </div>

                {/* 4. Grants */}
                <div className="card">
                  <div
                    style={{
                      fontSize: "14px",
                      fontWeight: 600,
                      color: "var(--text-primary)",
                      marginBottom: "12px",
                    }}
                  >
                    Grants
                  </div>
                  <div
                    style={{
                      fontSize: "18px",
                      fontWeight: 700,
                      color: "var(--text-primary)",
                      marginBottom: "4px",
                    }}
                  >
                    {`${ov.grants.granted_count ?? "-"} of ${ov.grants.required_count} granted`}
                  </div>
                  {ov.grants.missing && ov.grants.missing.length > 0 && (
                    <div
                      style={{
                        fontSize: "13px",
                        fontWeight: 600,
                        color: "var(--badge-red-text)",
                        marginBottom: "6px",
                      }}
                    >
                      {`${ov.grants.missing.length} missing`}
                    </div>
                  )}
                  {ov.grants.error && (
                    <div
                      style={{
                        fontSize: "12px",
                        color: "var(--badge-red-text)",
                        marginBottom: "6px",
                      }}
                    >
                      {ov.grants.error}
                    </div>
                  )}
                  <div
                    style={{
                      display: "flex",
                      flexDirection: "column",
                      alignItems: "flex-start",
                      gap: "8px",
                      marginTop: "6px",
                    }}
                  >
                    <button
                      type="button"
                      onClick={() => setGrantKitOpen(true)}
                      style={{
                        border: "none",
                        background: "transparent",
                        padding: 0,
                        fontSize: "13px",
                        fontWeight: 500,
                        color: "var(--color-primary)",
                        cursor: "pointer",
                      }}
                    >
                      View grant kit
                    </button>
                    <StatusBadge status={grantsBadgeLabel} />
                  </div>
                </div>
              </div>

              {/* Recent operations */}
              <div className="card" style={{ marginBottom: "16px", padding: 0 }}>
                <div
                  style={{
                    padding: "16px 20px 10px 20px",
                    fontSize: "14px",
                    fontWeight: 600,
                    color: "var(--text-primary)",
                  }}
                >
                  Recent operations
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
                          <th>Time</th>
                          <th>Case</th>
                          <th>Operation</th>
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
                          <th>Target</th>
                          <th>Result</th>
                          <th>Verified</th>
                        </tr>
                      </thead>
                      <tbody>
                        {recentOps.map((op) => (
                          <tr key={op.id}>
                            <td
                              style={{
                                color: "var(--text-muted)",
                                whiteSpace: "nowrap",
                              }}
                            >
                              {formatLocalTimeHHMM(op.created)}
                            </td>
                            <td style={{ whiteSpace: "nowrap" }}>
                              <Link
                                to={`/connectors/slack/${encodeURIComponent(currentTarget)}/activity`}
                                className="font-mono-code"
                                style={{
                                  color: "var(--color-primary)",
                                  textDecoration: "none",
                                  fontWeight: 500,
                                }}
                              >
                                {op.id}
                              </Link>
                            </td>
                            <td
                              className="font-mono-code"
                              style={{ whiteSpace: "nowrap" }}
                            >
                              {op.capability}
                            </td>
                            <td style={{ whiteSpace: "nowrap" }}>
                              <AccessBadge tier={op.tier} />
                            </td>
                            <td style={{ whiteSpace: "nowrap" }}>
                              <RiskBadge risk={op.risk} />
                            </td>
                            <td style={{ color: "var(--text-secondary)" }}>
                              {op.target || "-"}
                            </td>
                            <td style={{ whiteSpace: "nowrap" }}>
                              <StatusBadge
                                status={formatResultLabel(op.result)}
                              />
                            </td>
                            <td style={{ whiteSpace: "nowrap" }}>
                              {op.verified === true
                                ? "Yes"
                                : op.verified === false
                                  ? "No"
                                  : "-"}
                            </td>
                          </tr>
                        ))}
                        {recentOps.length === 0 && (
                          <tr>
                            <td colSpan={8} style={{ color: "var(--text-muted)" }}>
                              No operations yet
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              {/* Bottom 2-column row: Pause all writes + MCP */}
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  gap: "16px",
                }}
              >
                <div className="pause-panel">
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: "16px",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "flex-start", gap: "10px" }}>
                      <PauseCircle
                        size={18}
                        color="#b91c1c"
                        style={{ marginTop: "2px", flexShrink: 0 }}
                      />
                      <div>
                        <div
                          style={{
                            fontSize: "14px",
                            fontWeight: 600,
                            color: "var(--text-primary)",
                            marginBottom: "2px",
                          }}
                        >
                          Pause all writes
                        </div>
                        <div
                          style={{
                            fontSize: "13px",
                            color: "var(--text-secondary)",
                          }}
                        >
                          Stops every write through this connector at once. Reads
                          continue.
                        </div>
                      </div>
                    </div>

                    <button
                      type="button"
                      role="switch"
                      aria-checked={ov.paused}
                      aria-label="Pause all writes"
                      disabled={toggleDisabled}
                      title={toggleTitle}
                      onClick={handleTogglePause}
                      style={{
                        width: "42px",
                        height: "24px",
                        minWidth: "42px",
                        borderRadius: "9999px",
                        border: "none",
                        backgroundColor: ov.paused
                          ? "var(--color-primary)"
                          : "#d1d5db",
                        padding: "2px",
                        cursor: toggleDisabled ? "not-allowed" : "pointer",
                        opacity: toggleDisabled ? 0.55 : 1,
                        display: "inline-flex",
                        alignItems: "center",
                        justifyContent: ov.paused ? "flex-end" : "flex-start",
                        transition: "background-color 0.15s ease",
                      }}
                    >
                      <span
                        style={{
                          width: "20px",
                          height: "20px",
                          borderRadius: "9999px",
                          backgroundColor: "#ffffff",
                          boxShadow: "0 1px 2px rgba(0,0,0,0.18)",
                        }}
                      />
                    </button>
                  </div>

                  {pauseError && (
                    <div
                      role="alert"
                      style={{
                        marginTop: "10px",
                        padding: "8px 10px",
                        borderRadius: "var(--radius-sm)",
                        backgroundColor: "#ffffff",
                        border: "1px solid var(--border-pause)",
                        fontSize: "12px",
                        fontWeight: 600,
                        color: "var(--badge-red-text)",
                      }}
                    >
                      {pauseError}
                    </div>
                  )}

                  {confirmResumeOpen && (
                    <div
                      role="alertdialog"
                      aria-label="Confirm resume writes"
                      style={{
                        marginTop: "12px",
                        padding: "12px",
                        borderRadius: "var(--radius-md)",
                        backgroundColor: "#ffffff",
                        border: "1px solid var(--border-pause)",
                      }}
                    >
                      <div
                        style={{
                          fontSize: "13px",
                          fontWeight: 600,
                          color: "var(--text-primary)",
                          marginBottom: "8px",
                        }}
                      >
                        Resume writes through {ov.target}?
                      </div>
                      <div style={{ display: "flex", gap: "8px" }}>
                        <button
                          type="button"
                          className="btn-primary"
                          style={{ height: "30px", fontSize: "12px" }}
                          onClick={handleConfirmResume}
                        >
                          Confirm resume
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          style={{ height: "30px", fontSize: "12px" }}
                          onClick={() => setConfirmResumeOpen(false)}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </div>

                <div
                  className="card"
                  style={{
                    backgroundColor: "var(--bg-hover)",
                    color: "var(--text-muted)",
                  }}
                >
                  <div
                    style={{
                      fontSize: "14px",
                      fontWeight: 600,
                      color: "var(--text-muted)",
                      marginBottom: "4px",
                    }}
                  >
                    MCP
                  </div>
                  <div style={{ fontSize: "13px", color: "var(--text-muted)" }}>
                    Not exposed in this POC
                  </div>
                </div>
              </div>
            </>
          )}

          {/* SIGN-IN TAB */}
          {activeTab === "sign-in" && (
            <div className="card">
              <h2
                style={{
                  margin: "0 0 14px 0",
                  fontSize: "15px",
                  fontWeight: 600,
                  color: "var(--text-primary)",
                }}
              >
                Sign-in configuration
              </h2>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "220px 1fr",
                  gap: "12px 16px",
                  fontSize: "13px",
                  marginBottom: "16px",
                }}
              >
                <div style={{ color: "var(--text-muted)", fontWeight: 500 }}>
                  Token type
                </div>
                <div style={{ color: "var(--text-primary)", fontWeight: 500 }}>
                  User token (xoxp-)
                </div>
                <div style={{ color: "var(--text-muted)", fontWeight: 500 }}>
                  Credential storage
                </div>
                <div className="font-mono-code" style={{ color: "var(--text-primary)" }}>
                  Environment variable SLACK_USER_TOKEN (.env)
                </div>
              </div>
              <div
                style={{
                  padding: "10px 14px",
                  borderRadius: "var(--radius-md)",
                  backgroundColor: "var(--color-primary-soft)",
                  color: "var(--text-secondary)",
                  fontSize: "13px",
                }}
              >
                Secrets are write-only. App Pilot never shows them again.
              </div>
            </div>
          )}

          {/* PERMISSIONS TAB */}
          {activeTab === "permissions" && (
            <>
              <RolePermissionsBanner me={meData} />
              {Boolean(capsError) && <ErrorBanner error={capsError} />}
              {!capsError && (
                <div className="card" style={{ padding: 0, overflow: "hidden" }}>
                  <div style={{ overflowX: "auto" }}>
                    <table className="data-table" style={{ tableLayout: "fixed" }}>
                      <colgroup>
                        <col style={{ width: "21%" }} />
                        <col style={{ width: "8%" }} />
                        <col style={{ width: "14%" }} />
                        <col style={{ width: "10%" }} />
                        <col style={{ width: "9%" }} />
                        <col style={{ width: "30%" }} />
                        <col style={{ width: "8%" }} />
                      </colgroup>
                      <thead>
                        <tr>
                          <th>Capability</th>
                          <th>Kind</th>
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
                          <th>Reversible</th>
                          <th>Description</th>
                          <th style={{ textAlign: "right" }}>Action</th>
                        </tr>
                      </thead>
                      <tbody>
                        {caps.map((cap) => (
                          <tr key={cap.name}>
                            <td
                              className="font-mono-code"
                              style={{
                                whiteSpace: "nowrap",
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                              }}
                            >
                              {cap.name}
                            </td>
                            <td>
                              <KindBadge kind={cap.kind} />
                            </td>
                            <td>
                              <AccessBadge tier={cap.tier} />
                            </td>
                            <td>
                              <RiskBadge risk={cap.risk} />
                            </td>
                            <td style={{ whiteSpace: "nowrap" }}>
                              {cap.reversible ? "Yes" : "No"}
                            </td>
                            <td
                              title={cap.description}
                              style={{
                                color: "var(--text-muted)",
                                whiteSpace: "nowrap",
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                              }}
                            >
                              {cap.description}
                            </td>
                            <td style={{ textAlign: "right" }}>
                              <button
                                type="button"
                                className="btn-secondary"
                                style={{ height: "30px", padding: "0 10px", fontSize: "12px" }}
                                onClick={() => setRunModalCap(cap)}
                              >
                                Run
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </>
          )}

          {/* DATA TAB */}
          {activeTab === "data" && (
            <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
              {/* Accounts */}
              <div className="card" style={{ padding: 0, overflow: "hidden" }}>
                <div
                  style={{
                    padding: "14px 20px",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    borderBottom: "1px solid var(--border-default)",
                  }}
                >
                  <span style={{ fontSize: "14px", fontWeight: 600 }}>
                    Accounts ({accountsData.length})
                  </span>
                  <button
                    type="button"
                    className="btn-secondary"
                    style={{ height: "30px", fontSize: "12px" }}
                    onClick={loadAccounts}
                    disabled={accountsLoading}
                  >
                    <RefreshCw size={13} />
                    <span>Refresh</span>
                  </button>
                </div>
                {Boolean(accountsErr) && (
                  <div style={{ padding: "14px 20px" }}>
                    <ErrorBanner error={accountsErr} />
                  </div>
                )}
                {!accountsErr && (
                  <div style={{ overflowX: "auto" }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>ID</th>
                          <th>Username</th>
                          <th>Display name</th>
                          <th>Email</th>
                          <th>Kind</th>
                          <th>Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {accountsData.map((row, idx) => (
                          <tr key={String(row.id ?? idx)}>
                            <td className="font-mono-code">
                              {String(row.id ?? "-")}
                            </td>
                            <td className="font-mono-code">
                              {String(row.username ?? "-")}
                            </td>
                            <td>{String(row.display_name ?? "-")}</td>
                            <td style={{ color: "var(--text-muted)" }}>
                              {row.email ? String(row.email) : "-"}
                            </td>
                            <td>{String(row.kind ?? "-")}</td>
                            <td>
                              <StatusBadge status={String(row.status ?? "-")} />
                            </td>
                          </tr>
                        ))}
                        {accountsData.length === 0 && (
                          <tr>
                            <td colSpan={6} style={{ color: "var(--text-muted)" }}>
                              {accountsLoading ? "Loading…" : "No accounts returned."}
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              {/* Groups */}
              <div className="card" style={{ padding: 0, overflow: "hidden" }}>
                <div
                  style={{
                    padding: "14px 20px",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    borderBottom: "1px solid var(--border-default)",
                  }}
                >
                  <span style={{ fontSize: "14px", fontWeight: 600 }}>
                    User groups ({groupsData.length})
                  </span>
                  <button
                    type="button"
                    className="btn-secondary"
                    style={{ height: "30px", fontSize: "12px" }}
                    onClick={loadGroups}
                    disabled={groupsLoading}
                  >
                    <RefreshCw size={13} />
                    <span>Refresh</span>
                  </button>
                </div>
                {Boolean(groupsErr) && (
                  <div style={{ padding: "14px 20px" }}>
                    <ErrorBanner error={groupsErr} />
                  </div>
                )}
                {!groupsErr && (
                  <div style={{ overflowX: "auto" }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>ID</th>
                          <th>Handle</th>
                          <th>Name</th>
                          <th>Members</th>
                          <th>Managed</th>
                          <th>Disabled</th>
                        </tr>
                      </thead>
                      <tbody>
                        {groupsData.map((row, idx) => (
                          <tr key={String(row.id ?? idx)}>
                            <td className="font-mono-code">
                              {String(row.id ?? "-")}
                            </td>
                            <td className="font-mono-code">
                              {String(row.handle ?? row.name ?? "-")}
                            </td>
                            <td>{String(row.name ?? "-")}</td>
                            <td>
                              {row.user_count !== undefined && row.user_count !== null
                                ? String(row.user_count)
                                : "-"}
                            </td>
                            <td>{row.managed ? "Yes" : "No"}</td>
                            <td>{row.disabled ? "Yes" : "No"}</td>
                          </tr>
                        ))}
                        {groupsData.length === 0 && (
                          <tr>
                            <td colSpan={6} style={{ color: "var(--text-muted)" }}>
                              {groupsLoading ? "Loading…" : "No groups returned."}
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* ACTIVITY TAB */}
          {activeTab === "activity" && (
            <div style={{ display: "flex", flexDirection: "column", gap: "24px" }}>
              <OperationsSection
                target={currentTarget}
                refreshTick={refreshTick}
                compact
              />
              <AuditSection
                target={currentTarget}
                refreshTick={refreshTick}
                compact
              />
            </div>
          )}

          {/* SETTINGS TAB */}
          {activeTab === "settings" && (
            <div className="card">
              <h2
                style={{
                  margin: "0 0 14px 0",
                  fontSize: "15px",
                  fontWeight: 600,
                }}
              >
                Target settings
              </h2>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "220px 1fr",
                  gap: "12px 16px",
                  fontSize: "13px",
                }}
              >
                <div style={{ color: "var(--text-muted)" }}>Target</div>
                <div className="font-mono-code">{ov.target}</div>
                <div style={{ color: "var(--text-muted)" }}>Backend</div>
                <div>{ov.backend}</div>
                <div style={{ color: "var(--text-muted)" }}>Team ID</div>
                <div className="font-mono-code">
                  {ov.workspace.team_id ?? "-"}
                </div>
                <div style={{ color: "var(--text-muted)" }}>Policy mode</div>
                <div className="font-mono-code">
                  {ov.effective_permission.policy_mode}
                </div>
                <div style={{ color: "var(--text-muted)" }}>
                  Max writes per hour
                </div>
                <div>{ov.rate_budget.max_writes_per_hour}</div>
                <div style={{ color: "var(--text-muted)" }}>
                  Slack approvals
                </div>
                <div>
                  {!ov.slack_approvals?.enabled
                    ? "Off"
                    : ov.slack_approvals.interactive
                      ? "Buttons live"
                      : "Notifications only"}
                </div>
              </div>
            </div>
          )}

          {/* Grant Kit Modal */}
          {grantKitOpen && (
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
              onClick={() => setGrantKitOpen(false)}
            >
              <div
                className="card"
                style={{ width: "100%", maxWidth: "540px", padding: "24px" }}
                onClick={(e) => e.stopPropagation()}
                role="dialog"
                aria-modal="true"
                aria-labelledby="grant-kit-title"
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
                    id="grant-kit-title"
                    style={{ margin: 0, fontSize: "16px", fontWeight: 600 }}
                  >
                    Slack grant kit
                  </h2>
                  <button
                    type="button"
                    onClick={() => setGrantKitOpen(false)}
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

                <div
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    gap: "6px",
                    marginBottom: "16px",
                  }}
                >
                  {ov.grants.required.map((scope) => {
                    const isGranted = Boolean(
                      ov.grants.granted && ov.grants.granted.includes(scope)
                    );
                    return (
                      <div
                        key={scope}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: "8px",
                          fontSize: "13px",
                          padding: "6px 10px",
                          borderRadius: "6px",
                          backgroundColor: "var(--bg-page)",
                        }}
                      >
                        {isGranted ? (
                          <Check size={15} color="#16a34a" />
                        ) : (
                          <X size={15} color="#dc2626" />
                        )}
                        <span className="font-mono-code">{scope}</span>
                      </div>
                    );
                  })}
                </div>

                <div
                  style={{
                    fontSize: "13px",
                    fontWeight: 600,
                    marginBottom: "6px",
                  }}
                >
                  Install steps
                </div>
                <ol
                  style={{
                    margin: 0,
                    paddingLeft: "18px",
                    fontSize: "13px",
                    color: "var(--text-secondary)",
                    lineHeight: 1.6,
                  }}
                >
                  <li>Create a Slack app in your workspace.</li>
                  <li>Add these User Token Scopes under OAuth &amp; Permissions.</li>
                  <li>
                    Have an owner or admin install it and copy the{" "}
                    <code className="font-mono-code">xoxp-</code> token into{" "}
                    <code className="font-mono-code">.env</code>.
                  </li>
                </ol>
              </div>
            </div>
          )}

          {/* Run Capability Modal */}
          {runModalCap && (
            <RunCapabilityModal
              capability={runModalCap}
              target={currentTarget}
              me={meData}
              slackApprovals={ov.slack_approvals}
              onClose={() => setRunModalCap(null)}
              onCompleted={() => {
                loadOverviewAndOps();
                refreshAll();
              }}
            />
          )}
        </>
      )}
    </div>
  );
}
