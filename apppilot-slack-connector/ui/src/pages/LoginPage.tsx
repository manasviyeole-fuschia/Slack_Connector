import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { AlertTriangle, Eye, EyeOff, KeyRound, LayoutGrid } from "lucide-react";
import { BRANDING } from "../branding";
import { useAuth } from "../components/authStore";
import { ErrorBanner } from "../components/ErrorBanner";

interface LocationState {
  from?: { pathname?: string; search?: string };
}

function safeReturnPath(pathname?: string, search?: string): string {
  if (!pathname || !pathname.startsWith("/") || pathname.startsWith("//")) {
    return "/connectors/slack/connect";
  }
  if (pathname === "/login" || pathname === "/") {
    return "/connectors/slack/connect";
  }
  return `${pathname}${search ?? ""}`;
}

export function LoginPage() {
  const { meData, authConfigData, authReady, bootError, signIn, retryBoot } =
    useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const [workEmail, setWorkEmail] = useState("");
  const [accessKey, setAccessKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const state = location.state as LocationState | null;
  const fromPath = safeReturnPath(state?.from?.pathname, state?.from?.search);

  if (authReady && meData) {
    return <Navigate to={fromPath} replace />;
  }

  const keysConfigured = authConfigData ? authConfigData.configured : true;
  const missingVars = authConfigData?.missing ?? [];
  const orgTitle = authConfigData?.org_name || BRANDING.name;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!keysConfigured) return;
    if (!workEmail.trim() || !accessKey.trim()) {
      setError(
        new Error("Enter your @alias.id work email and access key to sign in.")
      );
      return;
    }
    setSubmitting(true);
    setError(null);
    const keyToSubmit = accessKey.trim();
    const emailToSubmit = workEmail.trim();
    try {
      await signIn(emailToSubmit, keyToSubmit);
      setAccessKey("");
      navigate(fromPath, { replace: true });
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      style={{
        minHeight: "100vh",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        backgroundColor: "var(--bg-page)",
        padding: "20px",
      }}
    >
      <div
        className="ref-card"
        style={{
          width: "100%",
          maxWidth: "420px",
          padding: "28px",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "10px",
            marginBottom: "20px",
          }}
        >
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              width: "34px",
              height: "34px",
              borderRadius: "8px",
              backgroundColor: "var(--ref-primary)",
              color: "#ffffff",
              flexShrink: 0,
            }}
          >
            <LayoutGrid size={16} />
          </span>
          <div style={{ minWidth: 0 }}>
            <div
              style={{
                fontSize: "15px",
                fontWeight: 700,
                color: "var(--text-primary)",
                lineHeight: 1.2,
              }}
            >
              {orgTitle}
            </div>
            <div
              style={{
                fontSize: "12px",
                color: "var(--text-muted)",
              }}
            >
              Slack Connector Console
            </div>
          </div>
        </div>

        <h1
          style={{
            margin: "0 0 6px 0",
            fontSize: "20px",
            fontWeight: 700,
            color: "var(--text-primary)",
          }}
        >
          Sign in
        </h1>
        <p
          style={{
            margin: "0 0 18px 0",
            fontSize: "13px",
            color: "var(--text-secondary)",
            lineHeight: 1.5,
          }}
        >
          Use your <span className="mono">@alias.id</span> work email and
          assigned operator or owner access key.
        </p>

        {Boolean(bootError) && (
          <div style={{ marginBottom: "14px" }}>
            <ErrorBanner error={bootError} />
            <button type="button" className="btn-secondary" onClick={retryBoot}>
              Retry connection
            </button>
          </div>
        )}

        {Boolean(error) && (
          <div style={{ marginBottom: "14px" }}>
            <ErrorBanner error={error} />
          </div>
        )}

        {authConfigData && !keysConfigured && (
          <div
            role="alert"
            style={{
              marginBottom: "16px",
              padding: "12px 14px",
              borderRadius: "8px",
              backgroundColor: "var(--badge-amber-bg)",
              border: "1px solid #fcd34d",
              color: "#92400e",
              fontSize: "13px",
              lineHeight: 1.45,
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                fontWeight: 600,
                marginBottom: "4px",
              }}
            >
              <AlertTriangle size={15} />
              <span>Missing sign-in keys in .env</span>
            </div>
            {authConfigData.error && (
              <div style={{ marginBottom: "4px" }}>{authConfigData.error}</div>
            )}
            {missingVars.length > 0 && (
              <div className="mono" style={{ fontSize: "12px", fontWeight: 600 }}>
                Missing: {missingVars.join(", ")}
              </div>
            )}
          </div>
        )}

        <form onSubmit={handleSubmit} autoComplete="off">
          <div style={{ marginBottom: "14px" }}>
            <label
              htmlFor="work-email-input"
              style={{
                display: "block",
                fontSize: "13px",
                fontWeight: 600,
                color: "var(--text-primary)",
                marginBottom: "6px",
              }}
            >
              Work email
            </label>
            <input
              id="work-email-input"
              type="email"
              autoComplete="email"
              autoFocus
              required
              disabled={!keysConfigured || submitting}
              value={workEmail}
              onChange={(e) => setWorkEmail(e.target.value)}
              placeholder="name@alias.id"
              style={{
                width: "100%",
                height: "38px",
                padding: "0 12px",
                borderRadius: "8px",
                border: "1px solid var(--border-strong)",
                fontSize: "13px",
                color: "var(--text-primary)",
                backgroundColor: "#ffffff",
                boxSizing: "border-box",
              }}
            />
          </div>

          <div style={{ marginBottom: "18px" }}>
            <label
              htmlFor="access-key-input"
              style={{
                display: "block",
                fontSize: "13px",
                fontWeight: 600,
                color: "var(--text-primary)",
                marginBottom: "6px",
              }}
            >
              Access key
            </label>
            <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
              <input
                id="access-key-input"
                type={showKey ? "text" : "password"}
                autoComplete="off"
                required
                disabled={!keysConfigured || submitting}
                value={accessKey}
                onChange={(e) => setAccessKey(e.target.value)}
                placeholder="Operator or owner access key"
                className="mono"
                style={{
                  width: "100%",
                  height: "38px",
                  padding: "0 40px 0 12px",
                  borderRadius: "8px",
                  border: "1px solid var(--border-strong)",
                  fontSize: "13px",
                  color: "var(--text-primary)",
                  backgroundColor: "#ffffff",
                  boxSizing: "border-box",
                }}
              />
              <button
                type="button"
                aria-label={showKey ? "Hide access key" : "Show access key"}
                title={showKey ? "Hide access key" : "Show access key"}
                onClick={() => setShowKey((v) => !v)}
                style={{
                  position: "absolute",
                  right: "6px",
                  height: "28px",
                  width: "28px",
                  border: "none",
                  borderRadius: "6px",
                  background: "transparent",
                  color: "#6b7280",
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  cursor: "pointer",
                }}
              >
                {showKey ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            className="ref-btn-primary"
            disabled={!keysConfigured || submitting}
            style={{ width: "100%", height: "38px", justifyContent: "center" }}
          >
            <KeyRound size={15} />
            <span>{submitting ? "Signing in..." : "Sign in"}</span>
          </button>
        </form>
      </div>
    </div>
  );
}
