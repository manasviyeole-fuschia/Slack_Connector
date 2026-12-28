import { useState } from "react";
import { Link } from "react-router-dom";
import { AlertCircle, CheckCircle2, Info, Lock, Send } from "lucide-react";
import {
  getHostFromUrl,
  requestSlackConnector,
  testSlackConnector,
  type MeResponse,
  type SlackConnectorStateResponse,
  type SlackTestStep,
} from "../../api";
import { ErrorBanner } from "../ErrorBanner";
import { SlackIcon } from "../SlackIcon";

interface Step1ConnectProps {
  stateData: SlackConnectorStateResponse;
  meData: MeResponse | null;
  target: string;
  onOneClickTested: (steps: SlackTestStep[]) => void;
  onChooseManual: () => void;
  onViewReviewReadOnly: () => void;
  onRequestSubmitted: () => void;
}

const REFERENCE_OTHER_APPS = [
  { id: "okta", name: "Okta", bg: "#1d4ed8", abbr: "ok" },
  { id: "entra", name: "Microsoft Entra ID", bg: "#2563eb", abbr: "En" },
  { id: "jira", name: "Jira", bg: "#0284c7", abbr: "Ji" },
  { id: "gws", name: "Google Workspace", bg: "#16a34a", abbr: "G" },
  { id: "github", name: "GitHub", bg: "#111827", abbr: "GH" },
];

export function Step1Connect({
  stateData,
  meData,
  target,
  onOneClickTested,
  onChooseManual,
  onViewReviewReadOnly,
  onRequestSubmitted,
}: Step1ConnectProps) {
  const isAdmin = Boolean(meData?.roles?.includes("admin"));
  const {
    env_slack_configured,
    workspace,
    health,
    pending_connector_requests,
  } = stateData;

  const [testingOneClick, setTestingOneClick] = useState(false);
  const [oneClickErr, setOneClickErr] = useState<unknown>(null);

  const [requestReason, setRequestReason] = useState("");
  const [submittingRequest, setSubmittingRequest] = useState(false);
  const [requestError, setRequestError] = useState<unknown>(null);
  const [requestCreatedMsg, setRequestCreatedMsg] = useState<string | null>(
    null
  );

  const workspaceLabel =
    workspace.name || getHostFromUrl(workspace.url) || target;

  const handleOneClick = async () => {
    setTestingOneClick(true);
    setOneClickErr(null);
    try {
      const res = await testSlackConnector(target);
      onOneClickTested(res.steps);
    } catch (err) {
      setOneClickErr(err);
    } finally {
      setTestingOneClick(false);
    }
  };

  const handleRequestConnector = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmittingRequest(true);
    setRequestError(null);
    setRequestCreatedMsg(null);
    try {
      const res = await requestSlackConnector({
        target,
        reason: requestReason.trim(),
      });
      setRequestCreatedMsg(
        `${res.message} Request ID: ${res.request.id}.`
      );
      setRequestReason("");
      onRequestSubmitted();
    } catch (err) {
      setRequestError(err);
    } finally {
      setSubmittingRequest(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "18px" }}>
      {/* Identity Provider / Signed-in Session Card */}
      <div className="ref-card">
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "12px",
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
            <SlackIcon size={38} />
            <div>
              <h2
                style={{
                  margin: 0,
                  fontSize: "15px",
                  fontWeight: 600,
                  color: "var(--text-primary)",
                }}
              >
                Signed-in workspace member
              </h2>
              <div
                style={{
                  marginTop: "3px",
                  fontSize: "13px",
                  color: "var(--text-secondary)",
                }}
              >
                <strong>{meData?.display_name || "Local user"}</strong>
                {meData?.email ? (
                  <>
                    {" "}
                    (<span className="mono">{meData.email}</span>)
                  </>
                ) : null}
                {" · Workspace: "}
                <strong>{workspaceLabel}</strong>{" "}
                {workspace.team_id ? (
                  <span className="mono">({workspace.team_id})</span>
                ) : null}
              </div>
            </div>
          </div>

          <span className="badge badge-green">
            <CheckCircle2 size={13} /> Authenticated
          </span>
        </div>
      </div>

      {/* Reference Pick an app Grid (Slack selected + others labeled Not active yet) */}
      <div className="ref-card" style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
        <div>
          <h2 style={{ margin: 0, fontSize: "15px", fontWeight: 700, color: "#111827" }}>
            Pick an app
          </h2>
          <div style={{ marginTop: "3px", fontSize: "12px", color: "#6b7280" }}>
            Slack is selected for this workspace ({workspaceLabel}). Additional
            connectors are marked Not active yet.
          </div>
        </div>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill, minmax(175px, 1fr))",
            gap: "10px",
          }}
        >
          <button
            type="button"
            className="ref-opt-card is-selected"
            style={{ padding: "12px" }}
            aria-pressed="true"
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", width: "100%" }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "8px", fontWeight: 700, fontSize: "13px", color: "#111827" }}>
                <SlackIcon size={24} /> Slack
              </span>
              <span className="badge badge-blue">Selected</span>
            </div>
            <span style={{ fontSize: "11px", color: "#4b5563" }}>
              2 ways to connect
            </span>
          </button>

          {REFERENCE_OTHER_APPS.map((app) => (
            <button
              key={app.id}
              type="button"
              disabled
              title="Not active yet"
              className="ref-opt-card"
              style={{
                padding: "12px",
                opacity: 0.65,
                cursor: "not-allowed",
                backgroundColor: "#f9fafb",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", width: "100%", gap: "6px" }}>
                <span style={{ display: "inline-flex", alignItems: "center", gap: "8px", fontWeight: 600, fontSize: "13px", color: "#374151" }}>
                  <span
                    style={{
                      width: "24px",
                      height: "24px",
                      borderRadius: "6px",
                      backgroundColor: app.bg,
                      color: "#ffffff",
                      fontSize: "11px",
                      fontWeight: 700,
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      flexShrink: 0,
                    }}
                  >
                    {app.abbr}
                  </span>
                  {app.name}
                </span>
              </div>
              <span className="badge badge-grey" style={{ fontSize: "10px" }}>
                Not active yet
              </span>
            </button>
          ))}
        </div>
      </div>

      {/* Main Connect Card */}
      {isAdmin ? (
        <div
          className="ref-card"
          style={{ display: "flex", flexDirection: "column", gap: "16px" }}
        >
          <div>
            <h2
              style={{
                margin: 0,
                fontSize: "16px",
                fontWeight: 700,
                color: "var(--text-primary)",
              }}
            >
              How do you want to connect Slack?
            </h2>
            <p
              style={{
                margin: "6px 0 0",
                fontSize: "13px",
                color: "var(--text-secondary)",
              }}
            >
              Workspace:{" "}
              <strong>
                {workspaceLabel}
                {workspace.team_id ? ` (${workspace.team_id})` : ""}
              </strong>
              . Uses the existing Slack token configured in <span className="mono">.env</span>{" "}
              (tokens never leave the server).
            </p>
          </div>

          <ErrorBanner error={oneClickErr} />

          {!env_slack_configured && (
            <div
              role="alert"
              style={{
                padding: "12px 14px",
                borderRadius: "8px",
                backgroundColor: "#fef2f2",
                border: "1px solid #fecaca",
                color: "#991b1b",
                fontSize: "13px",
                display: "flex",
                alignItems: "center",
                gap: "8px",
              }}
            >
              <AlertCircle size={16} />
              <span>
                Slack token check failed:{" "}
                {health.error || "Check SLACK_* tokens in .env and targets.yaml."}
              </span>
            </div>
          )}

          <div className="ref-choose-grid">
            <button
              type="button"
              disabled={testingOneClick}
              onClick={handleOneClick}
              className="ref-opt-card is-selected"
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  width: "100%",
                  gap: "8px",
                }}
              >
                <span
                  style={{
                    fontSize: "14px",
                    fontWeight: 700,
                    color: "#111827",
                  }}
                >
                  {testingOneClick ? "Testing Slack token..." : "One-click connect"}
                </span>
                <span className="badge badge-blue">Recommended</span>
              </div>
              <span
                style={{
                  fontSize: "13px",
                  color: "#4b5563",
                  lineHeight: 1.5,
                }}
              >
                Tests the server&apos;s existing <span className="mono">.env</span> Slack
                token and opens Review and activate immediately.
              </span>
            </button>

            <button
              type="button"
              onClick={onChooseManual}
              className="ref-opt-card"
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  width: "100%",
                  gap: "8px",
                }}
              >
                <span
                  style={{
                    fontSize: "14px",
                    fontWeight: 700,
                    color: "#111827",
                  }}
                >
                  Configure manually
                </span>
                <span className="badge badge-grey">Advanced</span>
              </div>
              <span
                style={{
                  fontSize: "13px",
                  color: "#4b5563",
                  lineHeight: 1.5,
                }}
              >
                Adjust install mode, capability permissions, reminder schedule,
                and write rate limits before activating.
              </span>
            </button>
          </div>

          <div className="ref-why-box">
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                fontWeight: 700,
                marginBottom: "6px",
              }}
            >
              <Info size={15} />
              How Slack credentials and guardrails work
            </div>
            <ul
              style={{
                margin: 0,
                paddingLeft: "18px",
                display: "flex",
                flexDirection: "column",
                gap: "4px",
              }}
            >
              <li>
                Slack tokens stay strictly on the server in{" "}
                <span className="mono">.env</span> and are never requested in
                or returned to the browser.
              </li>
              <li>
                Only sessions signed in with the owner key can activate, change
                permissions, or disconnect the workspace connector.
              </li>
              <li>
                Disconnecting turns the connection off inside App Pilot while
                leaving <span className="mono">.env</span> untouched.
              </li>
            </ul>
          </div>
        </div>
      ) : (
        /* Operator key view: read + request changes only */
        <div
          className="ref-card"
          style={{ display: "flex", flexDirection: "column", gap: "14px" }}
        >
          <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: "12px", flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "flex-start", gap: "12px" }}>
              <div
                style={{
                  width: "36px",
                  height: "36px",
                  borderRadius: "8px",
                  backgroundColor: "#f3f4f6",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  color: "#4b5563",
                  flexShrink: 0,
                }}
              >
                <Lock size={18} />
              </div>
              <div>
                <h2 style={{ margin: 0, fontSize: "16px", fontWeight: 700 }}>
                  Owner key required to activate or configure
                </h2>
                <p
                  style={{
                    margin: "6px 0 0",
                    fontSize: "13px",
                    color: "var(--text-secondary)",
                  }}
                >
                  You signed in with the operator key. Operators can view
                  connector settings and submit requests, while only the owner
                  key can activate, change permissions, or disconnect.
                </p>
              </div>
            </div>
            <button
              type="button"
              className="btn-secondary"
              onClick={onViewReviewReadOnly}
            >
              View settings (read-only)
            </button>
          </div>

          <ErrorBanner error={requestError} />

          {requestCreatedMsg && (
            <div className="ref-authok-banner" role="status">
              <div style={{ fontSize: "13px", color: "#166534", fontWeight: 600 }}>
                {requestCreatedMsg}
              </div>
              <Link to="/approvals" className="btn-secondary">
                View Approvals
              </Link>
            </div>
          )}

          <form
            onSubmit={handleRequestConnector}
            style={{
              display: "flex",
              flexDirection: "column",
              gap: "10px",
              maxWidth: "560px",
            }}
          >
            <label style={{ fontSize: "13px", fontWeight: 600 }}>
              Request change or activation note (optional)
              <input
                type="text"
                value={requestReason}
                onChange={(e) => setRequestReason(e.target.value)}
                placeholder="e.g. Enable usergroups:write or activate slack-sandbox"
                style={{
                  display: "block",
                  width: "100%",
                  marginTop: "6px",
                  height: "36px",
                  padding: "0 10px",
                  borderRadius: "8px",
                  border: "1px solid var(--border-default)",
                  fontSize: "13px",
                  boxSizing: "border-box",
                }}
              />
            </label>
            <div>
              <button
                type="submit"
                className="ref-btn-primary"
                disabled={submittingRequest}
              >
                <Send size={14} />{" "}
                {submittingRequest ? "Submitting..." : "Request this connector"}
              </button>
            </div>
          </form>

          {pending_connector_requests.length > 0 && (
            <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>
              Open requests for <span className="mono">{target}</span>:{" "}
              {pending_connector_requests.map((r) => r.id).join(", ")} (
              <Link to="/approvals">view in Approvals</Link>)
            </div>
          )}
        </div>
      )}
    </div>
  );
}
