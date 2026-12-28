import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  CheckCircle2,
  KeyRound,
  Lock,
  PlugZap,
  RefreshCw,
  Sliders,
  Unplug,
} from "lucide-react";
import {
  disconnectSlackConnector,
  formatLocalDateTime,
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
  const isAdmin = Boolean(meData?.roles?.includes("admin"));

  const [healthOpen, setHealthOpen] = useState(false);
  const [disconnectOpen, setDisconnectOpen] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [err, setErr] = useState<unknown>(null);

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

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "18px" }}>
      <ErrorBanner error={err} />

      {/* Connected Summary Banner */}
      <div className="ref-authok-banner">
        <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
          <CheckCircle2 size={20} color="#166534" />
          <div>
            <div style={{ fontSize: "15px", fontWeight: 700, color: "#166534" }}>
              Connected · {conn?.workspace_name || target}
            </div>
            <div style={{ fontSize: "12px", color: "#15803d", marginTop: "2px" }}>
              Team ID <span className="mono">{conn?.workspace_id || "-"}</span>{" "}
              · Storage: Encrypted SQLite database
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
          {isAdmin && (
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
            <Lock size={15} color="#166534" /> Encrypted DB
          </div>
          <div style={{ marginTop: "4px", fontSize: "12px", color: "var(--text-secondary)" }}>
            Write-only server storage; tokens never leave the backend.
          </div>
        </div>

        <div className="ref-card">
          <div style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-muted)", textTransform: "uppercase" }}>
            Token lifecycle
          </div>
          <div style={{ marginTop: "8px", fontSize: "15px", fontWeight: 700, display: "flex", alignItems: "center", gap: "6px" }}>
            <KeyRound size={15} color="#1d4ed8" />
            {conn?.rotation_enabled
              ? "12h rotation active"
              : "Does not expire, rotation off"}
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
                ? "Last check passed"
                : "Last check reported warnings"
              : "Run test in Configure or Overview"}
          </div>
        </div>
      </div>

      {/* Permissions & Links */}
      <div className="ref-card">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "10px", marginBottom: "10px" }}>
          <h3 style={{ margin: 0, fontSize: "15px", fontWeight: 700 }}>
            Granted OAuth scopes ({conn?.scopes?.length ?? 0})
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

      {/* Credential Health Dialog (real expiry/refresh data; NO simulated clock/failure buttons) */}
      <ModalDialog
        open={healthOpen}
        title="Credential health"
        subtitle={`Workspace ${conn?.workspace_name || target}`}
        onClose={() => setHealthOpen(false)}
        footer={
          <>
            {isAdmin && (
              <button
                type="button"
                className="btn-secondary"
                onClick={() => {
                  setHealthOpen(false);
                  onReconnect();
                }}
              >
                <RefreshCw size={14} /> Re-approve in Slack
              </button>
            )}
            <button
              type="button"
              className="ref-btn-primary"
              onClick={() => setHealthOpen(false)}
            >
              Done
            </button>
          </>
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "10px", fontSize: "13px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0", borderBottom: "1px solid var(--border-default)" }}>
            <span style={{ color: "var(--text-muted)" }}>Connection status</span>
            <span className="badge badge-green">{conn?.status || "unknown"}</span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0", borderBottom: "1px solid var(--border-default)" }}>
            <span style={{ color: "var(--text-muted)" }}>Token rotation</span>
            <span style={{ fontWeight: 600 }}>
              {conn?.rotation_enabled
                ? "Enabled (12h access token)"
                : "Does not expire, rotation off"}
            </span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0", borderBottom: "1px solid var(--border-default)" }}>
            <span style={{ color: "var(--text-muted)" }}>Token expires at</span>
            <span className="mono">
              {conn?.token_expires_at
                ? formatLocalDateTime(conn.token_expires_at)
                : "Does not expire"}
            </span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0", borderBottom: "1px solid var(--border-default)" }}>
            <span style={{ color: "var(--text-muted)" }}>Last refreshed</span>
            <span className="mono">
              {conn?.last_refreshed_at
                ? formatLocalDateTime(conn.last_refreshed_at)
                : "-"}
            </span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "8px 0" }}>
            <span style={{ color: "var(--text-muted)" }}>Updated at</span>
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
        subtitle={`This revokes stored credentials for ${conn?.workspace_name || target} and records the disconnection in the audit log.`}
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
          After disconnecting, write and read operations using the saved OAuth
          connection will stop until an admin reconnects Slack. Historical audit
          entries remain intact.
        </div>
      </ModalDialog>
    </div>
  );
}
