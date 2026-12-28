import { useState } from "react";
import { Link } from "react-router-dom";
import { AlertCircle, CheckCircle2, Info, Lock, Send } from "lucide-react";
import {
  requestSlackConnector,
  type MeResponse,
  type SlackConnectorStateResponse,
} from "../../api";
import { ErrorBanner } from "../ErrorBanner";
import { SlackIcon } from "../SlackIcon";

interface Step1ConnectProps {
  stateData: SlackConnectorStateResponse;
  meData: MeResponse | null;
  target: string;
  onChooseOneClick: () => void;
  onChooseManual: () => void;
  onRequestSubmitted: () => void;
}

export function Step1Connect({
  stateData,
  meData,
  target,
  onChooseOneClick,
  onChooseManual,
  onRequestSubmitted,
}: Step1ConnectProps) {
  const isAdmin = Boolean(meData?.roles?.includes("admin"));
  const { oauth_config, pending_connector_requests } = stateData;

  const [showUnconfiguredNotice, setShowUnconfiguredNotice] = useState(false);
  const [requestReason, setRequestReason] = useState("");
  const [submittingRequest, setSubmittingRequest] = useState(false);
  const [requestError, setRequestError] = useState<unknown>(null);
  const [requestCreatedMsg, setRequestCreatedMsg] = useState<string | null>(
    null
  );

  const handleOneClick = () => {
    if (!oauth_config.configured) {
      setShowUnconfiguredNotice(true);
      return;
    }
    onChooseOneClick();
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
      {/* Identity Provider Card — shows real App Pilot session, NO second SSO step */}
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
                Your identity provider
              </h2>
              <div
                style={{
                  marginTop: "3px",
                  fontSize: "13px",
                  color: "var(--text-secondary)",
                }}
              >
                Signed in as{" "}
                <strong>{meData?.display_name || "Local user"}</strong>
                {meData?.email ? (
                  <>
                    {" "}
                    (<span className="mono">{meData.email}</span>)
                  </>
                ) : null}
              </div>
            </div>
          </div>

          <span className="badge badge-green">
            <CheckCircle2 size={13} /> Authenticated
          </span>
        </div>
      </div>

      {/* Main Connect Card */}
      {isAdmin ? (
        <div className="ref-card" style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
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
              Target workspace config: <span className="mono">{target}</span>.
              One-click connect goes straight to Slack&apos;s OAuth approval
              page because you are already signed in to your identity provider.
            </p>
          </div>

          <div className="ref-choose-grid">
            <button
              type="button"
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
                <span style={{ fontSize: "14px", fontWeight: 700, color: "#111827" }}>
                  One-click connect
                </span>
                <span className="badge badge-blue">Recommended</span>
              </div>
              <span style={{ fontSize: "13px", color: "#4b5563", lineHeight: 1.5 }}>
                Redirects directly to Slack&apos;s OAuth approval screen as a
                confidential server-side web app, then shows Review and
                activate.
              </span>
              {!oauth_config.configured && (
                <span style={{ fontSize: "12px", color: "#b45309", fontWeight: 600 }}>
                  Slack app OAuth not configured yet
                </span>
              )}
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
                <span style={{ fontSize: "14px", fontWeight: 700, color: "#111827" }}>
                  Configure manually
                </span>
                <span className="badge badge-grey">Advanced</span>
              </div>
              <span style={{ fontSize: "13px", color: "#4b5563", lineHeight: 1.5 }}>
                Configure Slack install mode, requested scopes, token rotation
                reminders, and write rate limits before activating.
              </span>
            </button>
          </div>

          {/* Unconfigured Slack OAuth Warning (Stage e not yet wired / missing env vars) */}
          {(!oauth_config.configured || showUnconfiguredNotice) &&
            !oauth_config.configured && (
              <div
                role="alert"
                style={{
                  padding: "14px 16px",
                  borderRadius: "8px",
                  backgroundColor: "#fffbeb",
                  border: "1px solid #fde68a",
                  color: "#78350f",
                  display: "flex",
                  flexDirection: "column",
                  gap: "6px",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "8px",
                    fontSize: "13px",
                    fontWeight: 700,
                  }}
                >
                  <AlertCircle size={16} />
                  Slack app is not configured
                </div>
                <div style={{ fontSize: "13px", lineHeight: 1.5 }}>
                  One-click Slack OAuth requires the following server
                  environment variables to be set before connecting:
                </div>
                <div className="mono" style={{ fontSize: "12px", fontWeight: 600 }}>
                  {oauth_config.missing.join(", ")}
                </div>
                <div style={{ fontSize: "12px", color: "#92400e" }}>
                  Existing CLI/lab tokens in <span className="mono">.env</span>{" "}
                  are never treated as an active OAuth connection. You can still{" "}
                  <button
                    type="button"
                    onClick={onChooseManual}
                    style={{
                      border: "none",
                      background: "transparent",
                      padding: 0,
                      color: "var(--ref-primary)",
                      fontWeight: 600,
                      textDecoration: "underline",
                      cursor: "pointer",
                    }}
                  >
                    configure permissions and limits manually
                  </button>
                  .
                </div>
              </div>
            )}

          {/* Truthful Explainer Box */}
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
              How App Pilot connects to Slack
            </div>
            <ul style={{ margin: 0, paddingLeft: "18px", display: "flex", flexDirection: "column", gap: "4px" }}>
              <li>
                Uses confidential OAuth 2.0 Web App flow on the server with a
                client secret and session-bound <span className="mono">state</span>.
              </li>
              <li>
                Slack access tokens last 12 hours when token rotation is enabled
                and refresh early on the server; when rotation is off, tokens do
                not expire.
              </li>
              <li>
                Credentials are encrypted at rest inside App Pilot&apos;s server
                SQLite database and are never returned to the browser.
              </li>
            </ul>
          </div>
        </div>
      ) : (
        /* Non-admin No-Permission / Request State */
        <div className="ref-card" style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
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
                Admin permission required to connect Slack
              </h2>
              <p
                style={{
                  margin: "6px 0 0",
                  fontSize: "13px",
                  color: "var(--text-secondary)",
                }}
              >
                Only workspace admins can authorize or configure Slack
                connections. You can submit a connector request to users with
                the approver role.
              </p>
            </div>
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
            style={{ display: "flex", flexDirection: "column", gap: "10px", maxWidth: "560px" }}
          >
            <label style={{ fontSize: "13px", fontWeight: 600 }}>
              Request note (optional)
              <input
                type="text"
                value={requestReason}
                onChange={(e) => setRequestReason(e.target.value)}
                placeholder="e.g. Need Slack user group automation for finance-team"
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
              Open connector requests for <span className="mono">{target}</span>:{" "}
              {pending_connector_requests.map((r) => r.id).join(", ")} (
              <Link to="/approvals">view in Approvals</Link>)
            </div>
          )}
        </div>
      )}
    </div>
  );
}
