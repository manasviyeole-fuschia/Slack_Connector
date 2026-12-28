import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useSearchParams } from "react-router-dom";
import { AlertTriangle, LayoutGrid, ArrowRight } from "lucide-react";
import { startSsoLogin } from "../api";
import { BRANDING } from "../branding";
import { useAuth } from "../components/authStore";
import { ErrorBanner } from "../components/ErrorBanner";

interface LocationState {
  from?: { pathname?: string; search?: string };
}

function safeRelativePath(pathname?: string, search?: string): string {
  if (!pathname || !pathname.startsWith("/") || pathname.startsWith("//")) {
    return "/";
  }
  if (pathname === "/login") {
    return "/";
  }
  return `${pathname}${search ?? ""}`;
}

export function LoginPage() {
  const { meData, authConfigData, authReady, bootError, retryBoot } = useAuth();
  const location = useLocation();
  const [searchParams] = useSearchParams();

  const [workEmail, setWorkEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(() => {
    const cbError = searchParams.get("error");
    return cbError ? new Error(cbError) : null;
  });

  const state = location.state as LocationState | null;
  const returnTo = safeRelativePath(state?.from?.pathname, state?.from?.search);

  if (authReady && meData) {
    return <Navigate to={returnTo} replace />;
  }

  const ssoConfigured = authConfigData ? authConfigData.configured : true;
  const missingVars = authConfigData?.missing ?? [];
  const orgTitle = authConfigData?.org_name || BRANDING.name;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!ssoConfigured) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await startSsoLogin({
        return_to: returnTo,
        login_hint: workEmail.trim() || undefined,
      });
      window.location.assign(res.authorize_url);
    } catch (err) {
      setError(err);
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
        className="card"
        style={{
          width: "100%",
          maxWidth: "420px",
          padding: "28px",
          borderRadius: "10px",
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
              width: "32px",
              height: "32px",
              borderRadius: "8px",
              backgroundColor: "var(--color-primary)",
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
            color: "var(--text-muted)",
            lineHeight: 1.45,
          }}
        >
          Sign in with your organization identity provider.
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

        {authConfigData && !ssoConfigured && (
          <div
            role="alert"
            style={{
              marginBottom: "16px",
              padding: "12px 14px",
              borderRadius: "var(--radius-md)",
              backgroundColor: "var(--badge-amber-bg)",
              border: "1px solid #fcd34d",
              color: "var(--badge-amber-fg)",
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
                marginBottom: "6px",
              }}
            >
              <AlertTriangle size={15} />
              <span>SSO is not configured</span>
            </div>
            <div>
              Set the following environment variables in{" "}
              <code className="font-mono-code">.env</code> to enable sign-in:
            </div>
            <ul
              className="font-mono-code"
              style={{
                margin: "6px 0 0 18px",
                padding: 0,
                fontSize: "12px",
              }}
            >
              {missingVars.map((v) => (
                <li key={v}>{v}</li>
              ))}
            </ul>
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div style={{ marginBottom: "16px" }}>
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
              disabled={!ssoConfigured || submitting}
              value={workEmail}
              onChange={(e) => setWorkEmail(e.target.value)}
              placeholder="you@company.com"
              style={{
                width: "100%",
                height: "38px",
                padding: "0 12px",
                borderRadius: "var(--radius-md)",
                border: "1px solid var(--border-strong)",
                fontSize: "13px",
                color: "var(--text-primary)",
                backgroundColor: ssoConfigured
                  ? "var(--bg-surface)"
                  : "var(--bg-subtle)",
              }}
            />
          </div>

          <button
            type="submit"
            className="btn-primary"
            disabled={!ssoConfigured || submitting}
            style={{ width: "100%", height: "38px", justifyContent: "center" }}
          >
            <span>{submitting ? "Redirecting…" : "Continue with SSO"}</span>
            <ArrowRight size={15} />
          </button>
        </form>
      </div>
    </div>
  );
}
