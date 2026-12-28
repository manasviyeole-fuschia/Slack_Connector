import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  CheckCircle2,
  KeyRound,
  Lock,
  PlugZap,
  RefreshCw,
  Send,
  Sliders,
  Unplug,
} from "lucide-react";
import {
  disconnectSlackConnector,
  formatLocalDateTime,
  requestSlackConnector,
  type MeResponse,
  type SlackConnectorStateResponse,
} from "../../api";
import { ErrorBanner } from "../ErrorBanner";
import { ModalDialog } from "../ModalDialog";

interface Step3LiveViewProps {
  stateData: SlackConnectorStateResponse;
  meData: MeResponse | null;
  target: string;
  onChangePermissions: () => void;
  onReconnect: () => void;
  onDisconnected: () => void;
}

export function Step3LiveView({
  stateData,
  meData,
  target,
  onChangePermissions,
  onReconnect,
  onDisconnected,
}: Step3LiveViewProps) {
  const conn = stateData.connection;
  const lim = stateData.limits;
  const isOwner = Boolean(meData?.roles?.includes("admin"));

  const [healthOpen, setHealthOpen] = useState(false);
  const [disconnectOpen, setDisconnectOpen] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [reqMsg, setReqMsg] = useState<string | null>(null);
  const [reqBusy, setReqBusy] = useState(false);

  const handleDisconnect = async () => {
    setDisconnecting(true);
    setErr(null);
    try {
      await disconnectSlackConnector(target);
      setDisconnectOpen(false);
      onDisconnected();
    } catch (e) {
      setErr(e);
    } finally {
      setDisconnecting(false);
    }
  };

  const handleRequestChange = async () => {
    setReqBusy(true);
    setErr(null);
    setReqMsg(null);
    try {
      const res = await requestSlackConnector({
        target,
        reason: `Request permission/config change on live connector ${target}`,
      });
      setReqMsg(`${res.message} Request ID: ${res.request.id}`);
    } catch (e) {
      setErr(e);
    } finally {
      setReqBusy(false);
    }
  };

  const workspaceName =
    stateData.workspace.name || conn?.workspace_name || target;
  const workspaceId = stateData.workspace.team_id || conn?.workspace_id || "-";

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "18px" }}>
      <ErrorBanner error={err} />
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

      {/* Connected Summary Banner */}
      <div className="ref-authok-banner">
        <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
          <CheckCircle2 size={20} color="#166534" />
          <div>
            <div style={{ fontSize: "15px", fontWeight: 700, color: "#166534" }}>
              Slack is live · {workspaceName}
            </div>
            <div style={{ fontSize: "12px", color: "#15803d", marginTop: "2px" }}>
              Team ID <span className="mono">{workspaceId}</span> · Credential
              source: <span className="mono">.env</span> (server-only)
            </div>
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => setHealthOpen(true)}
          >
            <Activity size={14} /> Credential health
          </button>
          {isOwner ? (
            <>
              <button
                type="button"
                className="btn-secondary"
                onClick={onChangePermissions}
              >
                <Sliders size={14} /> Change permissions
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={onReconnect}
              >
                <RefreshCw size={14} /> Reconnect
              </button>
              <button
                type="button"
                className="btn-secondary"
                style={{ color: "#b91c1c", borderColor: "#fecaca" }}
                onClick={() => setDisconnectOpen(true)}
              >
                <Unplug size={14} /> Disconnect
              </button>
            </>
          ) : (
            <button
              type="button"
              className="btn-secondary"
              disabled={reqBusy}
              onClick={handleRequestChange}
            >
              <Send size={14} />{" "}
              {reqBusy ? "Submitting..." : "Request permission change"}
            </button>
          )}
        </div>
      </div>

      {/* Live Overview Grid */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
          gap: "14px",
        }}
      >
        <div className="ref-card">
          <div style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-muted)", textTransform: "uppercase" }}>
            Credential storage
          </div>
          <div style={{ marginTop: "8px", fontSize: "15px", fontWeight: 700, display: "flex", alignItems: "center", gap: "6px" }}>
            <Lock size={15} color="#166534" /> Server .env
          </div>
          <div style={{ marginTop: "4px", fontSize: "12px", color: "var(--text-secondary)" }}>
            Tokens live on the server and are never shown in the UI.
          </div>
        </div>

        <div className="ref-card">
          <div style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-muted)", textTransform: "uppercase" }}>
            Credential health
          </div>
          <div style={{ marginTop: "8px", fontSize: "15px", fontWeight: 700, display: "flex", alignItems: "center", gap: "6px" }}>
            <KeyRound size={15} color="#1d4ed8" />
            {stateData.health.status}
          </div>
          <div style={{ marginTop: "4px", fontSize: "12px", color: "var(--text-secondary)" }}>
            Reminder: every {conn?.reauth_days ?? 180} days ({conn?.notify_group || "IT Admins"})
          </div>
        </div>

        <div className="ref-card">
          <div style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-muted)", textTransform: "uppercase" }}>
            Rate &amp; ceiling limits
          </div>
          <div style={{ marginTop: "8px", fontSize: "15px", fontWeight: 700 }}>
            {lim.ceiling}
          </div>
          <div style={{ marginTop: "4px", fontSize: "12px", color: "var(--text-secondary)" }}>
            {lim.max_writes_per_hour} writes/hr{lim.paused ? " · Paused" : ""}
          </div>
        </div>

        <div className="ref-card">
          <div style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-muted)", textTransform: "uppercase" }}>
            Install mode &amp; test
          </div>
          <div style={{ marginTop: "8px", fontSize: "15px", fontWeight: 700, display: "flex", alignItems: "center", gap: "6px" }}>
            <PlugZap size={15} color="#1d4ed8" />
            {conn?.install_mode === "consent_org"
              ? "Org-wide install"
              : "Workspace install"}
          </div>
          <div style={{ marginTop: "4px", fontSize: "12px", color: "var(--text-secondary)" }}>
            {conn?.test_summary
              ? conn.test_summary.ok
                ? "Verified on activation"
                : "Last check reported warnings"
              : stateData.env_slack_configured
              ? "auth.test healthy"
              : "Unreachable"}
          </div>
        </div>
      </div>

      {/* Permissions & Links */}
      <div className="ref-card">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "10px", marginBottom: "10px" }}>
          <h3 style={{ margin: 0, fontSize: "15px", fontWeight: 700 }}>
            Active Slack scopes ({conn?.scopes?.length ?? 0})
          </h3>
          <Link
            to={`/connectors/slack/${encodeURIComponent(target)}`}
            className="btn-secondary"
          >
            Open workspace Overview
          </Link>
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
          {(conn?.scopes ?? []).map((sc) => (
            <span key={sc} className="badge badge-grey mono">
              {sc}
            </span>
          ))}
          {(!conn?.scopes || conn.scopes.length === 0) && (
            <span style={{ fontSize: "13px", color: "var(--text-muted)" }}>
              No scopes saved.
            </span>
          )}
        </div>
      </div>

      {/* Credential Health Dialog */}
      <ModalDialog
        open={healthOpen}
        title="Credential health"
        subtitle={`Workspace ${workspaceName}`}
        onClose={() => setHealthOpen(false)}
        footer={
          <button
            type="button"
            className="ref-btn-primary"
            onClick={() => setHealthOpen(false)}
          >
            Done
          </button>
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "10px", fontSize: "13px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0", borderBottom: "1px solid var(--border-default)" }}>
            <span style={{ color: "var(--text-muted)" }}>App connection state</span>
            <span className="badge badge-green">{conn?.status || "active"}</span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0", borderBottom: "1px solid var(--border-default)" }}>
            <span style={{ color: "var(--text-muted)" }}>Workspace check (auth.test)</span>
            <span style={{ fontWeight: 600 }}>{stateData.health.status}</span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0", borderBottom: "1px solid var(--border-default)" }}>
            <span style={{ color: "var(--text-muted)" }}>Credential storage</span>
            <span className="mono">Server .env (never returned to UI)</span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0" }}>
            <span style={{ color: "var(--text-muted)" }}>Last updated</span>
            <span className="mono">
              {conn?.updated_at ? formatLocalDateTime(conn.updated_at) : "-"}
            </span>
          </div>
        </div>
      </ModalDialog>

      {/* Disconnect Confirmation Dialog */}
      <ModalDialog
        open={disconnectOpen}
        title="Disconnect Slack workspace?"
        subtitle={`Turns the connection off in App Pilot for ${workspaceName}. Your .env file will not be modified.`}
        onClose={() => setDisconnectOpen(false)}
        footer={
          <>
            <button
              type="button"
              className="btn-secondary"
              disabled={disconnecting}
              onClick={() => setDisconnectOpen(false)}
            >
              Cancel
            </button>
            <button
              type="button"
              className="ref-btn-primary"
              style={{ backgroundColor: "#dc2626", borderColor: "#dc2626" }}
              disabled={disconnecting}
              onClick={handleDisconnect}
            >
              {disconnecting ? "Disconnecting..." : "Confirm disconnect"}
            </button>
          </>
        }
      >
        <div style={{ fontSize: "13px", color: "var(--text-secondary)", lineHeight: 1.5 }}>
          After disconnecting, write and read capabilities on{" "}
          <span className="mono">{target}</span> are blocked in App Pilot until an
          owner reconnects and activates it again. Your <span className="mono">.env</span>{" "}
          tokens remain untouched on disk.
        </div>
      </ModalDialog>
    </div>
  );
}
