import { useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  Bot,
  CheckCircle2,
  ChevronDown,
  Lock,
  Play,
  RefreshCw,
  Send,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import {
  activateSlackConnector,
  requestSlackConnector,
  saveSlackConfig,
  testSlackConnector,
  type MeResponse,
  type SlackConnectorStateResponse,
  type SlackInstallMode,
  type SlackTestStep,
} from "../../api";
import { AuditSection } from "../AuditSection";
import { ErrorBanner } from "../ErrorBanner";
import { ModalDialog } from "../ModalDialog";
import { ScopePermissionsSection } from "./ScopePermissionsSection";

interface ChecklistStep {
  id: string;
  label: string;
  status: "pending" | "running" | "done" | "error";
  detail?: string;
}

interface Step2ConfigureAndReviewProps {
  mode: "review" | "manual";
  stateData: SlackConnectorStateResponse;
  meData: MeResponse | null;
  target: string;
  initialTestSteps?: SlackTestStep[] | null;
  refreshTick: number;
  onBack: () => void;
  onSaved: () => void;
  onActivated: () => void;
}

function NotActiveYetPill() {
  return (
    <span className="badge badge-grey" style={{ fontSize: "11px" }}>
      Not active yet
    </span>
  );
}

export function Step2ConfigureAndReview({
  mode,
  stateData,
  meData,
  target,
  initialTestSteps = null,
  refreshTick,
  onBack,
  onSaved,
  onActivated,
}: Step2ConfigureAndReviewProps) {
  const conn = stateData.connection;
  const lim = stateData.limits;
  const isOwner = Boolean(meData?.roles?.includes("admin"));

  const [installMode, setInstallMode] = useState<SlackInstallMode>(
    conn?.install_mode ?? "consent_workspace"
  );
  const [scopes, setScopes] = useState<string[]>(
    conn?.scopes?.length ? conn.scopes : stateData.default_read_scopes
  );
  const [alertsChannelEnabled, setAlertsChannelEnabled] = useState<boolean>(
    conn?.alerts_channel_enabled ?? false
  );
  const [deactivateEnabled, setDeactivateEnabled] = useState<boolean>(
    conn?.deactivate_enabled ?? false
  );
  const [reauthDays, setReauthDays] = useState<number>(conn?.reauth_days ?? 180);
  const [notifyGroup, setNotifyGroup] = useState<string>(
    conn?.notify_group ?? "IT Admins"
  );
  const [maxWritesPerHour, setMaxWritesPerHour] = useState<number>(
    lim.max_writes_per_hour ?? 20
  );
  const [ceiling, setCeiling] = useState<"Read only" | "Read and change">(
    lim.ceiling ?? "Read and change"
  );
  const [paused, setPaused] = useState<boolean>(lim.paused ?? false);

  const [saving, setSaving] = useState(false);
  const [saveErr, setSaveErr] = useState<unknown>(null);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);

  const [testing, setTesting] = useState(false);
  const [testSteps, setTestSteps] = useState<SlackTestStep[] | null>(
    initialTestSteps ?? conn?.test_summary?.steps ?? null
  );

  const [reqNote, setReqNote] = useState("");
  const [reqBusy, setReqBusy] = useState(false);
  const [reqMsg, setReqMsg] = useState<string | null>(null);

  // Dialogs: Rotation -> Connecting checklist -> Success
  const [rotationOpen, setRotationOpen] = useState(false);
  const [checklistOpen, setChecklistOpen] = useState(false);
  const [checklistBusy, setChecklistBusy] = useState(false);
  const [checklistSteps, setChecklistSteps] = useState<ChecklistStep[]>([]);
  const [checklistError, setChecklistError] = useState<string | null>(null);
  const [successOpen, setSuccessOpen] = useState(false);

  const persistConfig = async () => {
    await saveSlackConfig({
      target,
      install_mode: installMode,
      scopes,
      alerts_channel_enabled: alertsChannelEnabled,
      deactivate_enabled:
        installMode === "consent_org" ? deactivateEnabled : false,
      reauth_days: reauthDays,
      notify_group: notifyGroup.trim() || "IT Admins",
      limits: {
        max_writes_per_hour: maxWritesPerHour,
        ceiling,
        paused,
      },
    });
  };

  const handleSaveOnly = async () => {
    if (!isOwner) return;
    setSaving(true);
    setSaveErr(null);
    setSaveMsg(null);
    try {
      await persistConfig();
      setSaveMsg("Configuration saved to the server.");
      onSaved();
    } catch (err) {
      setSaveErr(err);
    } finally {
      setSaving(false);
    }
  };

  const handleRunTest = async () => {
    if (!isOwner) return;
    setTesting(true);
    setSaveErr(null);
    try {
      const res = await testSlackConnector(target);
      setTestSteps(res.steps);
    } catch (err) {
      setSaveErr(err);
    } finally {
      setTesting(false);
    }
  };

  const handleRequestChange = async () => {
    setReqBusy(true);
    setSaveErr(null);
    setReqMsg(null);
    try {
      const res = await requestSlackConnector({
        target,
        reason:
          reqNote.trim() ||
          `Requested permissions: ${scopes.join(", ")} (ceiling: ${ceiling})`,
      });
      setReqMsg(`${res.message} Request ID: ${res.request.id}`);
      setReqNote("");
      onSaved();
    } catch (err) {
      setSaveErr(err);
    } finally {
      setReqBusy(false);
    }
  };

  const runActivationPipeline = async () => {
    if (!isOwner) return;
    setRotationOpen(false);
    setChecklistOpen(true);
    setChecklistBusy(true);
    setChecklistError(null);

    const initial: ChecklistStep[] = [
      { id: "save", label: "Save permissions and limits", status: "running" },
      { id: "test", label: "Verify .env Slack token against workspace", status: "pending" },
      { id: "activate", label: "Mark connector live in App Pilot", status: "pending" },
    ];
    setChecklistSteps(initial);

    const updateStep = (id: string, patch: Partial<ChecklistStep>) => {
      setChecklistSteps((prev) =>
        prev.map((s) => (s.id === id ? { ...s, ...patch } : s))
      );
    };

    try {
      await persistConfig();
      updateStep("save", { status: "done", detail: "Saved to App Pilot database" });

      updateStep("test", { status: "running" });
      const testRes = await testSlackConnector(target);
      setTestSteps(testRes.steps);
      updateStep("test", {
        status: testRes.ok ? "done" : "error",
        detail: testRes.steps.map((s) => s.detail).join(" · "),
      });
      if (!testRes.ok) {
        throw new Error(
          testRes.steps.find((s) => !s.ok)?.detail ||
            "Slack workspace verification failed"
        );
      }

      updateStep("activate", { status: "running" });
      await activateSlackConnector(target);
      updateStep("activate", {
        status: "done",
        detail: "Slack connector active in App Pilot",
      });

      setChecklistBusy(false);
      setChecklistOpen(false);
      setSuccessOpen(true);
      onSaved();
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Connector activation failed";
      setChecklistSteps((prev) =>
        prev.map((s) =>
          s.status === "running" ? { ...s, status: "error", detail: msg } : s
        )
      );
      setChecklistError(msg);
      setChecklistBusy(false);
    }
  };

  const tokenOk = stateData.env_slack_configured;
  const workspaceName =
    stateData.workspace.name || conn?.workspace_name || target;
  const workspaceId = stateData.workspace.team_id || conn?.workspace_id || "-";

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
      {/* Prefilled Banner */}
      {tokenOk ? (
        <div className="ref-authok-banner" role="status">
          <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
            <CheckCircle2 size={18} color="#166534" />
            <div>
              <div style={{ fontSize: "14px", fontWeight: 700, color: "#166534" }}>
                {mode === "manual"
                  ? `Configure manually · ${workspaceName}`
                  : `Slack token verified · ${workspaceName}`}
              </div>
              <div style={{ fontSize: "12px", color: "#15803d", marginTop: "2px" }}>
                Workspace ID <span className="mono">{workspaceId}</span> ·
                Credential source: <span className="mono">.env</span> (server-only)
              </div>
            </div>
          </div>
          <span className="badge badge-green">
            {conn?.status === "active" ? "Live" : "Ready to activate"}
          </span>
        </div>
      ) : (
        <div
          role="alert"
          style={{
            padding: "14px 16px",
            borderRadius: "10px",
            backgroundColor: "#fef2f2",
            border: "1px solid #fecaca",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "12px",
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
            <AlertCircle size={18} color="#b91c1c" />
            <div>
              <div style={{ fontSize: "14px", fontWeight: 700, color: "#991b1b" }}>
                Slack token check failed
              </div>
              <div style={{ fontSize: "12px", color: "#7f1d1d", marginTop: "2px" }}>
                {stateData.health.error ||
                  "Verify SLACK_* environment variables before activating."}
              </div>
            </div>
          </div>
          <span className="badge badge-red">Unreachable</span>
        </div>
      )}

      {!isOwner && (
        <div
          style={{
            padding: "12px 14px",
            borderRadius: "8px",
            backgroundColor: "#eff6ff",
            border: "1px solid #bfdbfe",
            color: "#1e3a8a",
            fontSize: "13px",
          }}
        >
          Signed in with the <strong>operator key</strong>. Controls below are
          read-only; submit a change request at the bottom if updates are needed.
        </div>
      )}

      <ErrorBanner error={saveErr} />
      {saveMsg && (
        <div className="ref-authok-banner" role="status">
          <span style={{ fontSize: "13px", fontWeight: 600, color: "#166534" }}>
            {saveMsg}
          </span>
        </div>
      )}
      {reqMsg && (
        <div className="ref-authok-banner" role="status">
          <span style={{ fontSize: "13px", fontWeight: 600, color: "#166534" }}>
            {reqMsg}
          </span>
          <Link to="/approvals" className="btn-secondary">
            View Approvals
          </Link>
        </div>
      )}

      {/* Collapsible 1: Test */}
      <details className="ref-accordion" open>
        <summary>
          <span>Test connection &amp; scopes</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            {testSteps ? (
              testSteps.every((s) => s.ok) ? (
                <span className="badge badge-green">Passed</span>
              ) : (
                <span className="badge badge-red">Failed</span>
              )
            ) : (
              <span className="badge badge-grey">Not run</span>
            )}
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "12px", flexWrap: "wrap" }}>
            <span style={{ fontSize: "13px", color: "var(--text-secondary)" }}>
              Tests the <span className="mono">.env</span> Slack token against{" "}
              <span className="mono">auth.test</span> and reads granted scopes.
            </span>
            {isOwner && (
              <button
                type="button"
                className="btn-secondary"
                disabled={testing}
                onClick={handleRunTest}
              >
                <Play size={14} /> {testing ? "Testing..." : "Run test"}
              </button>
            )}
          </div>
          {testSteps && (
            <div style={{ marginTop: "12px", display: "flex", flexDirection: "column", gap: "8px" }}>
              {testSteps.map((st) => (
                <div
                  key={st.id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "10px",
                    padding: "8px 10px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-default)",
                    backgroundColor: "#f9fafb",
                  }}
                >
                  <span style={{ display: "flex", alignItems: "center", gap: "8px", fontSize: "13px", fontWeight: 500 }}>
                    {st.ok ? (
                      <CheckCircle2 size={15} color="#166534" />
                    ) : (
                      <XCircle size={15} color="#b91c1c" />
                    )}
                    {st.label}
                  </span>
                  <span style={{ fontSize: "12px", color: st.ok ? "#166534" : "#b91c1c" }}>
                    {st.detail}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </details>

      {/* Collapsible 2: Sign-in / Install method */}
      <details className="ref-accordion" open={mode === "manual"}>
        <summary>
          <span>Sign-in method</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            <span className="badge badge-blue">
              {installMode === "consent_org"
                ? "Org-wide app install"
                : "Single-workspace install"}
            </span>
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body">
          <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
            <label
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: "10px",
                cursor: isOwner ? "pointer" : "not-allowed",
              }}
            >
              <input
                type="radio"
                name="installMode"
                disabled={!isOwner}
                checked={installMode === "consent_org"}
                onChange={() => setInstallMode("consent_org")}
                style={{ marginTop: "3px" }}
              />
              <span>
                <span style={{ fontSize: "13px", fontWeight: 600 }}>
                  Org-wide app install (Enterprise Grid / Business+)
                </span>
                <span style={{ display: "block", fontSize: "12px", color: "var(--text-secondary)", marginTop: "2px" }}>
                  Required if you enable User Token (<span className="mono">xoxp-</span>) SCIM
                  account deactivation.
                </span>
              </span>
            </label>
            <label
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: "10px",
                cursor: isOwner ? "pointer" : "not-allowed",
              }}
            >
              <input
                type="radio"
                name="installMode"
                disabled={!isOwner}
                checked={installMode === "consent_workspace"}
                onChange={() => {
                  setInstallMode("consent_workspace");
                  setDeactivateEnabled(false);
                  setScopes((prev) =>
                    prev.filter((s) => s !== "admin" && s !== "admin.users:write")
                  );
                }}
                style={{ marginTop: "3px" }}
              />
              <span>
                <span style={{ fontSize: "13px", fontWeight: 600 }}>
                  Single-workspace install
                </span>
                <span style={{ display: "block", fontSize: "12px", color: "var(--text-secondary)", marginTop: "2px" }}>
                  Covers one Slack workspace. Account deactivation/reactivation
                  remains disabled.
                </span>
              </span>
            </label>
          </div>
        </div>
      </details>

      {/* Collapsible 3: Permissions */}
      <details className="ref-accordion" open>
        <summary>
          <span>Permissions &amp; scopes</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            <span className="badge badge-grey">{scopes.length} scopes</span>
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body">
          <ScopePermissionsSection
            catalog={stateData.catalog}
            permissionGroups={stateData.permission_groups}
            scopes={scopes}
            installMode={installMode}
            alertsChannelEnabled={alertsChannelEnabled}
            deactivateEnabled={deactivateEnabled}
            disabled={!isOwner}
            onChangeScopes={setScopes}
            onChangeAlertsEnabled={setAlertsChannelEnabled}
            onChangeDeactivateEnabled={setDeactivateEnabled}
          />
        </div>
      </details>

      {/* Collapsible 4: Agents who can access (brought back from reference, labeled Not active yet) */}
      <details className="ref-accordion">
        <summary>
          <span>Agents who can access</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            <NotActiveYetPill />
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body" style={{ display: "flex", flexDirection: "column", gap: "10px", opacity: 0.72 }}>
          <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>
            Agent-level access bindings are not backed yet and are disabled.
          </div>
          {["Access review agent", "Helpdesk agent", "Security triage agent"].map((ag) => (
            <label key={ag} title="Not active yet" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "8px 10px", borderRadius: "6px", border: "1px solid var(--border-default)", backgroundColor: "#f9fafb", cursor: "not-allowed" }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "8px", fontSize: "13px" }}>
                <input type="checkbox" disabled />
                <Bot size={14} color="#6b7280" /> {ag}
              </span>
              <NotActiveYetPill />
            </label>
          ))}
        </div>
      </details>

      {/* Collapsible 5: Credential rotation */}
      <details className="ref-accordion">
        <summary>
          <span>Credential rotation &amp; reminder</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            <span className="badge badge-grey">
              {reauthDays}d reminder · {notifyGroup}
            </span>
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body" style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: "12px" }}>
            <label style={{ fontSize: "13px", fontWeight: 600 }}>
              Re-authorization reminder (days)
              <input
                type="number"
                min={30}
                max={365}
                disabled={!isOwner}
                value={reauthDays}
                onChange={(e) =>
                  setReauthDays(Number.parseInt(e.target.value || "180", 10))
                }
                style={{
                  display: "block",
                  width: "100%",
                  marginTop: "6px",
                  height: "36px",
                  padding: "0 10px",
                  borderRadius: "8px",
                  border: "1px solid var(--border-default)",
                  boxSizing: "border-box",
                }}
              />
            </label>
            <label style={{ fontSize: "13px", fontWeight: 600 }}>
              Notify group
              <input
                type="text"
                disabled={!isOwner}
                value={notifyGroup}
                onChange={(e) => setNotifyGroup(e.target.value)}
                style={{
                  display: "block",
                  width: "100%",
                  marginTop: "6px",
                  height: "36px",
                  padding: "0 10px",
                  borderRadius: "8px",
                  border: "1px solid var(--border-default)",
                  boxSizing: "border-box",
                }}
              />
            </label>
            <label style={{ fontSize: "13px", fontWeight: 600, color: "#6b7280" }} title="Not active yet">
              <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
                On rotation failure <NotActiveYetPill />
              </span>
              <select
                disabled
                defaultValue="keep"
                style={{
                  display: "block",
                  width: "100%",
                  marginTop: "6px",
                  height: "36px",
                  padding: "0 10px",
                  borderRadius: "8px",
                  border: "1px solid var(--border-default)",
                  backgroundColor: "#f3f4f6",
                }}
              >
                <option value="keep">Keep existing token live and alert</option>
              </select>
            </label>
          </div>
        </div>
      </details>

      {/* Collapsible 6: Limits */}
      <details className="ref-accordion">
        <summary>
          <span>Limits &amp; write ceiling</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            <span className="badge badge-grey">
              {maxWritesPerHour}/hr · {ceiling}
            </span>
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: "12px" }}>
          <label style={{ fontSize: "13px", fontWeight: 600 }}>
            Max writes per hour
            <input
              type="number"
              min={0}
              max={500}
              disabled={!isOwner}
              value={maxWritesPerHour}
              onChange={(e) =>
                setMaxWritesPerHour(Number.parseInt(e.target.value || "0", 10))
              }
              style={{
                display: "block",
                width: "100%",
                marginTop: "6px",
                height: "36px",
                padding: "0 10px",
                borderRadius: "8px",
                border: "1px solid var(--border-default)",
                boxSizing: "border-box",
              }}
            />
          </label>
          <label style={{ fontSize: "13px", fontWeight: 600 }}>
            Permission ceiling
            <select
              disabled={!isOwner}
              value={ceiling}
              onChange={(e) =>
                setCeiling(
                  e.target.value === "Read only"
                    ? "Read only"
                    : "Read and change"
                )
              }
              style={{
                display: "block",
                width: "100%",
                marginTop: "6px",
                height: "36px",
                padding: "0 10px",
                borderRadius: "8px",
                border: "1px solid var(--border-default)",
                backgroundColor: "#ffffff",
                boxSizing: "border-box",
              }}
            >
              <option value="Read and change">Read and change</option>
              <option value="Read only">Read only</option>
            </select>
          </label>
          <label style={{ fontSize: "13px", fontWeight: 600, color: "#6b7280" }} title="Not active yet">
            <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
              Bulk change threshold <NotActiveYetPill />
            </span>
            <input
              type="text"
              disabled
              value="Disabled"
              style={{
                display: "block",
                width: "100%",
                marginTop: "6px",
                height: "36px",
                padding: "0 10px",
                borderRadius: "8px",
                border: "1px solid var(--border-default)",
                backgroundColor: "#f3f4f6",
                boxSizing: "border-box",
              }}
            />
          </label>
          <label
            style={{
              display: "flex",
              alignItems: "center",
              gap: "8px",
              fontSize: "13px",
              fontWeight: 600,
            }}
          >
            <input
              type="checkbox"
              disabled={!isOwner}
              checked={paused}
              onChange={(e) => setPaused(e.target.checked)}
            />
            Pause all writes immediately
          </label>
        </div>
      </details>

      {/* Collapsible 7: Credential storage */}
      <details className="ref-accordion">
        <summary>
          <span>Credential storage</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            <span className="badge badge-grey">Server .env</span>
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body" style={{ display: "flex", flexDirection: "column", gap: "10px", fontSize: "13px" }}>
          <label style={{ display: "flex", alignItems: "center", gap: "8px", fontWeight: 600 }}>
            <input type="radio" checked readOnly />
            <Lock size={14} color="#166534" />
            Server environment (.env) — tokens stay on the backend and are never shown in the UI
          </label>
          <label title="Not active yet" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", color: "#6b7280", cursor: "not-allowed" }}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <input type="radio" disabled /> Your external vault (HashiCorp Vault / AWS KMS)
            </span>
            <NotActiveYetPill />
          </label>
        </div>
      </details>

      {/* Collapsible 8: Audit logs */}
      <details className="ref-accordion">
        <summary>
          <span>Audit logs</span>
          <ChevronDown size={15} />
        </summary>
        <div className="ref-accordion-body" style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
          <label title="Not active yet" style={{ display: "inline-flex", alignItems: "center", gap: "8px", fontSize: "12px", color: "#6b7280", cursor: "not-allowed" }}>
            <input type="checkbox" disabled /> Stream events to SIEM / Splunk <NotActiveYetPill />
          </label>
          <AuditSection target={target} refreshTick={refreshTick} />
        </div>
      </details>

      {/* Bottom Action Row */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "12px",
          flexWrap: "wrap",
          paddingTop: "6px",
        }}
      >
        <button type="button" className="btn-secondary" onClick={onBack}>
          Back
        </button>

        {isOwner ? (
          <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn-secondary"
              disabled={saving}
              onClick={handleSaveOnly}
            >
              {saving ? "Saving..." : "Save configuration"}
            </button>
            <button
              type="button"
              className="ref-btn-primary"
              disabled={!tokenOk}
              onClick={() => setRotationOpen(true)}
            >
              <ShieldCheck size={15} /> Activate connector
            </button>
          </div>
        ) : (
          <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
            <input
              type="text"
              value={reqNote}
              onChange={(e) => setReqNote(e.target.value)}
              placeholder="Optional change note for owner"
              style={{
                height: "36px",
                padding: "0 10px",
                borderRadius: "8px",
                border: "1px solid var(--border-default)",
                fontSize: "13px",
              }}
            />
            <button
              type="button"
              className="ref-btn-primary"
              disabled={reqBusy}
              onClick={handleRequestChange}
            >
              <Send size={14} /> {reqBusy ? "Submitting..." : "Request changes"}
            </button>
          </div>
        )}
      </div>

      {/* Rotation & Activation Confirmation Dialog */}
      <ModalDialog
        open={rotationOpen}
        title="Confirm credential policy before activating"
        subtitle={`Workspace: ${workspaceName} (${target})`}
        onClose={() => setRotationOpen(false)}
        footer={
          <>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => setRotationOpen(false)}
            >
              Cancel
            </button>
            <button
              type="button"
              className="ref-btn-primary"
              onClick={runActivationPipeline}
            >
              Continue &amp; activate
            </button>
          </>
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "10px", fontSize: "13px", color: "var(--text-secondary)" }}>
          <div>
            <strong>Credential source:</strong> Server <span className="mono">.env</span> Slack
            token (write-only; never exposed in browser).
          </div>
          <div>
            <strong>Re-authorization reminder:</strong> Every{" "}
            <span className="mono">{reauthDays}</span> days (notify{" "}
            <strong>{notifyGroup}</strong>).
          </div>
          <div>
            <strong>Write ceiling:</strong> {ceiling} ({maxWritesPerHour}/hr
            max writes{paused ? ", paused" : ""}).
          </div>
          <div style={{ paddingTop: "6px" }}>
            <button type="button" className="btn-secondary" disabled title="Not active yet">
              Rotate now <NotActiveYetPill />
            </button>
          </div>
        </div>
      </ModalDialog>

      {/* Connecting Checklist Dialog */}
      <ModalDialog
        open={checklistOpen}
        title="Connecting to Slack..."
        subtitle="Verifying .env token, permissions, and activating connector"
        preventClose={checklistBusy}
        onClose={() => setChecklistOpen(false)}
        footer={
          !checklistBusy ? (
            <>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setChecklistOpen(false)}
              >
                Close
              </button>
              {checklistError && (
                <button
                  type="button"
                  className="ref-btn-primary"
                  onClick={runActivationPipeline}
                >
                  <RefreshCw size={14} /> Retry
                </button>
              )}
            </>
          ) : undefined
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
          {checklistSteps.map((st) => (
            <div
              key={st.id}
              style={{
                padding: "10px 12px",
                borderRadius: "8px",
                border: "1px solid var(--border-default)",
                backgroundColor: st.status === "error" ? "#fef2f2" : "#f9fafb",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: "8px", fontSize: "13px", fontWeight: 600 }}>
                {st.status === "done" && <CheckCircle2 size={15} color="#166534" />}
                {st.status === "error" && <XCircle size={15} color="#b91c1c" />}
                {st.status === "running" && <RefreshCw size={15} color="#1d4ed8" />}
                {st.status === "pending" && (
                  <span style={{ width: "14px", height: "14px", borderRadius: "999px", border: "1px solid #9ca3af", display: "inline-block" }} />
                )}
                <span>{st.label}</span>
              </div>
              {st.detail && (
                <div style={{ marginTop: "4px", marginLeft: "23px", fontSize: "12px", color: st.status === "error" ? "#b91c1c" : "var(--text-secondary)" }}>
                  {st.detail}
                </div>
              )}
            </div>
          ))}
        </div>
      </ModalDialog>

      {/* Success Dialog */}
      <ModalDialog
        open={successOpen}
        title="Slack connector is live"
        subtitle={`Workspace ${workspaceName} is active and ready.`}
        onClose={() => {
          setSuccessOpen(false);
          onActivated();
        }}
        footer={
          <button
            type="button"
            className="ref-btn-primary"
            onClick={() => {
              setSuccessOpen(false);
              onActivated();
            }}
          >
            Go to Live view
          </button>
        }
      >
        <div className="ref-authok-banner">
          <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
            <CheckCircle2 size={20} color="#166534" />
            <div style={{ fontSize: "13px", color: "#166534" }}>
              Permissions ({scopes.length} scopes) and write limits (
              {maxWritesPerHour}/hr, {ceiling}) are saved and enforced on the
              server.
            </div>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
}
