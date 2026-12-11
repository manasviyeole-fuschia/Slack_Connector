import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { KeyRound, LayoutGrid } from "lucide-react";
import { BRANDING } from "../branding";
import { useAuth } from "../components/authStore";
import { ErrorBanner } from "../components/ErrorBanner";

interface LocationState {
  from?: { pathname?: string; search?: string };
}

export function LoginPage() {
  const { meData, authReady, bootError, signIn, retryBoot } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const [accessKey, setAccessKey] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const state = location.state as LocationState | null;
  const fromPath =
    state?.from?.pathname && state.from.pathname !== "/login"
      ? `${state.from.pathname}${state.from.search ?? ""}`
      : "/";

  if (authReady && meData) {
    return <Navigate to={fromPath} replace />;
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!accessKey.trim()) {
      setError(new Error("Please enter an access key."));
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await signIn(accessKey);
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
        padding: "24px",
      }}
    >
      <div
        className="card"
        style={{ width: "100%", maxWidth: "400px", padding: "28px" }}
      >
        <div
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "8px",
            marginBottom: "18px",
          }}
        >
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              width: "28px",
              height: "28px",
              borderRadius: "var(--radius-sm)",
              backgroundColor: "var(--color-primary)",
              color: "#ffffff",
            }}
          >
            <LayoutGrid size={15} />
          </span>
          <span
            style={{
              fontSize: "15px",
              fontWeight: 700,
              color: "var(--text-primary)",
            }}
          >
            {BRANDING.name}
          </span>
        </div>

        <h1
          style={{
            margin: "0 0 18px 0",
            fontSize: "22px",
            fontWeight: 700,
            color: "var(--text-primary)",
          }}
        >
          Sign in
        </h1>

        {Boolean(bootError) && (
          <div style={{ marginBottom: "14px" }}>
            <ErrorBanner error={bootError} />
            <button type="button" className="btn-secondary" onClick={retryBoot}>
              Retry connection
            </button>
          </div>
        )}

        {Boolean(error) && <ErrorBanner error={error} />}

        <form onSubmit={handleSubmit}>
          <div style={{ marginBottom: "16px" }}>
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
            <input
              id="access-key-input"
              type="password"
              autoComplete="off"
              autoFocus
              value={accessKey}
              onChange={(e) => setAccessKey(e.target.value)}
              placeholder="Enter your personal access key"
              className="font-mono-code"
              style={{
                width: "100%",
                height: "38px",
                padding: "0 12px",
                borderRadius: "var(--radius-md)",
                border: "1px solid var(--border-strong)",
                fontSize: "13px",
                color: "var(--text-primary)",
              }}
            />
          </div>

          <button
            type="submit"
            className="btn-primary"
            disabled={submitting}
            style={{ width: "100%", height: "38px" }}
          >
            <KeyRound size={15} />
            <span>{submitting ? "Signing in…" : "Sign in"}</span>
          </button>
        </form>

        <p
          style={{
            margin: "14px 0 0 0",
            fontSize: "12px",
            color: "var(--text-muted)",
            lineHeight: 1.45,
          }}
        >
          Access keys are stored in memory only — refreshing the page signs you
          out.
        </p>
      </div>
    </div>
  );
}
