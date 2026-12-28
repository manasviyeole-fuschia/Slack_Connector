import { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  Lock,
  Play,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import {
  activateSlackConnector,
  saveSlackConfig,
  testSlackConnector,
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
  target: string;
  refreshTick: number;
  onBack: () => void;
  onSaved: () => void;
  onActivated: () => void;
}

export function Step2ConfigureAndReview({
  mode,
  stateData,
  target,
  refreshTick,
  onBack,
  onSaved,
  onActivated,
}: Step2ConfigureAndReviewProps) {
  const conn = stateData.connection;
  const lim = stateData.limits;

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
    conn?.test_summary?.steps ?? null
  );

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

  const runActivationPipeline = async () => {
    setRotationOpen(false);
    setChecklistOpen(true);
    setChecklistBusy(true);
    setChecklistError(null);

    const initial: ChecklistStep[] = [
      { id: "save", label: "Save connector configuration & limits", status: "running" },
      { id: "test", label: "Run Slack configuration & credential checks", status: "pending" },
      { id: "activate", label: "Verify saved Slack OAuth authorization", status: "pending" },
    ];
    setChecklistSteps(initial);

    const updateStep = (
      id: string,
      patch: Partial<ChecklistStep>
    ) => {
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

      updateStep("activate", { status: "running" });
      await activateSlackConnector(target);
      updateStep("activate", {
        status: "done",
        detail: "Slack OAuth connection active",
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

  const hasOAuthToken = Boolean(conn?.has_token && conn?.status === "active");

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
      {/* Auth Status Banner */}
      {hasOAuthToken ? (
        <div className="ref-authok-banner" role="status">
          <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
            <CheckCircle2 size={18} color="#166534" />
            <div>
              <div style={{ fontSize: "14px", fontWeight: 700, color: "#166534" }}>
                Approved in Slack / Authenticated
              </div>
              <div style={{ fontSize: "12px", color: "#15803d", marginTop: "2px" }}>
                Workspace:{" "}
                <strong>{conn?.workspace_name || target}</strong> (
                <span className="mono">{conn?.workspace_id || "-"}</span>)
              </div>
            </div>
          </div>
          <span className="badge badge-green">OAuth verified</span>
        </div>
      ) : (
        <div
          role="status"
          style={{
            padding: "14px 16px",
            borderRadius: "10px",
            backgroundColor: "#fffbeb",
            border: "1px solid #fde68a",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "12px",
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
            <AlertCircle size={18} color="#b45309" />
            <div>
              <div style={{ fontSize: "14px", fontWeight: 700, color: "#92400e" }}>
                {mode === "manual"
                  ? "Configure manually"
                  : "Review settings (Slack authorization pending)"}
              </div>
              <div style={{ fontSize: "12px", color: "#78350f", marginTop: "2px" }}>
                Target <span className="mono">{target}</span> does not have a
                saved Slack OAuth token yet. Settings saved here are enforced by
                the server immediately.
              </div>
            </div>
          </div>
          <span className="badge badge-amber">Not authorized yet</span>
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

      {/* Collapsible 1: Test */}
      <details className="ref-accordion" open>
        <summary>
          <span>Test connection &amp; scopes</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            {testSteps ? (
              testSteps.every((s) => s.ok) ? (
                <span className="badge badge-green">Passing</span>
              ) : (
                <span className="badge badge-amber">Attention needed</span>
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
              Runs server checks against Slack OAuth app config and saved
              workspace credentials.
            </span>
            <button
              type="button"
              className="btn-secondary"
              disabled={testing}
              onClick={handleRunTest}
            >
              <Play size={14} /> {testing ? "Testing..." : "Run test"}
            </button>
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

      {/* Collapsible 2: Sign-in method */}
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
                cursor: "pointer",
              }}
            >
              <input
                type="radio"
                name="installMode"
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
                cursor: "pointer",
              }}
            >
              <input
                type="radio"
                name="installMode"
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
            onChangeScopes={setScopes}
            onChangeAlertsEnabled={setAlertsChannelEnabled}
            onChangeDeactivateEnabled={setDeactivateEnabled}
          />
        </div>
      </details>

      {/* Collapsible 4: Credential rotation */}
      <details className="ref-accordion">
        <summary>
          <span>Credential rotation &amp; reminder</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            <span className="badge badge-grey">
              {conn?.rotation_enabled
                ? "12h token rotation active"
                : "Does not expire, rotation off"}
            </span>
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body" style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
          <div style={{ fontSize: "13px", color: "var(--text-secondary)" }}>
            When Slack token rotation is enabled in your Slack app, access
            tokens last 12 hours and App Pilot refreshes them automatically on the
            server. Otherwise tokens do not expire and App Pilot tracks a
            re-authorization reminder interval below.
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "12px" }}>
            <label style={{ fontSize: "13px", fontWeight: 600 }}>
              Re-authorization reminder (days)
              <input
                type="number"
                min={30}
                max={365}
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
              Notify group before expiry
              <input
                type="text"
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
          </div>
        </div>
      </details>

      {/* Collapsible 5: Limits */}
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
        <div className="ref-accordion-body" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "12px" }}>
          <label style={{ fontSize: "13px", fontWeight: 600 }}>
            Max writes per hour
            <input
              type="number"
              min={0}
              max={500}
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
          <label
            style={{
              display: "flex",
              alignItems: "center",
              gap: "8px",
              fontSize: "13px",
              fontWeight: 600,
              marginTop: "22px",
            }}
          >
            <input
              type="checkbox"
              checked={paused}
              onChange={(e) => setPaused(e.target.checked)}
            />
            Pause all writes immediately
          </label>
        </div>
      </details>

      {/* Collapsible 6: Credential storage */}
      <details className="ref-accordion">
        <summary>
          <span>Credential storage</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
            <span className="badge badge-grey">Encrypted DB</span>
            <ChevronDown size={15} />
          </span>
        </summary>
        <div className="ref-accordion-body" style={{ display: "flex", alignItems: "center", gap: "10px", fontSize: "13px", color: "var(--text-secondary)" }}>
          <Lock size={15} />
          Tokens are encrypted at rest inside App Pilot&apos;s SQLite database
          using your configured server encryption key. Credentials are write-only
          and never returned to the browser.
        </div>
      </details>

      {/* Collapsible 7: Audit logs */}
      <details className="ref-accordion">
        <summary>
          <span>Audit logs</span>
          <ChevronDown size={15} />
        </summary>
        <div className="ref-accordion-body">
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
            onClick={() => setRotationOpen(true)}
          >
            <ShieldCheck size={15} /> Activate connector
          </button>
        </div>
      </div>

      {/* Rotation Confirmation Dialog */}
      <ModalDialog
        open={rotationOpen}
        title="Confirm credential policy before activating"
        subtitle={`Target: ${target}`}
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
            <strong>Token lifecycle:</strong>{" "}
            {conn?.rotation_enabled
              ? "Slack 12-hour rotating tokens active (server auto-refresh)."
              : "Non-expiring token mode (rotation off in Slack)."}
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
        </div>
      </ModalDialog>

      {/* Connecting Checklist Dialog (real backend calls, zero fake timers) */}
      <ModalDialog
        open={checklistOpen}
        title="Connecting to Slack..."
        subtitle="Running server verification and activation checks"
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
        subtitle={`Workspace ${conn?.workspace_name || target} is connected and ready.`}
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
              {maxWritesPerHour}/hr, {ceiling}) are active and enforced on the
              server.
            </div>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
}
