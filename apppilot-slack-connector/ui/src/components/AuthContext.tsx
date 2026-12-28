import {
  useCallback,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { LogOut, ShieldAlert } from "lucide-react";
import { Navigate, useLocation } from "react-router-dom";
import {
  ApiError,
  authConfig as fetchAuthConfigApi,
  clearCsrfToken,
  loginWithKey,
  logout as logoutApi,
  me as fetchMeApi,
  subscribeUnauthorized,
  type AuthConfigResponse,
  type MeResponse,
} from "../api";
import { BRANDING } from "../branding";
import { AuthContext, useAuth } from "./authStore";
import { ErrorBanner } from "./ErrorBanner";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [meData, setMeData] = useState<MeResponse | null>(null);
  const [authConfigData, setAuthConfigData] = useState<AuthConfigResponse | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [bootError, setBootError] = useState<unknown>(null);
  const [probeTick, setProbeTick] = useState(0);

  const retryBoot = useCallback(() => {
    setAuthReady(false);
    setBootError(null);
    setProbeTick((n) => n + 1);
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchAuthConfigApi().catch(() => null),
      fetchMeApi(undefined, { skipAuthRedirect: true })
        .then((res) => ({ ok: true as const, res }))
        .catch((err) => ({ ok: false as const, err })),
    ]).then(([cfg, meResult]) => {
      if (!active) return;
      setAuthConfigData(cfg);
      if (meResult.ok) {
        setMeData(meResult.res);
        setBootError(null);
      } else if (
        meResult.err instanceof ApiError &&
        meResult.err.httpStatus === 401
      ) {
        clearCsrfToken();
        setMeData(null);
        setBootError(null);
      } else {
        setMeData(null);
        setBootError(meResult.err);
      }
      setAuthReady(true);
    });
    return () => {
      active = false;
    };
  }, [probeTick]);

  useEffect(() => {
    return subscribeUnauthorized(() => {
      clearCsrfToken();
      setMeData(null);
    });
  }, []);

  const signIn = useCallback(async (email: string, accessKey: string) => {
    await loginWithKey({ email, access_key: accessKey });
    const meRes = await fetchMeApi(undefined, { skipAuthRedirect: true });
    setMeData(meRes);
    setBootError(null);
  }, []);

  const signOut = useCallback(async (): Promise<string> => {
    let nextUrl = "/login";
    try {
      const res = await logoutApi();
      if (res.logout_url) {
        nextUrl = res.logout_url;
      }
    } catch {
      // Clear client session state even if network request fails.
    }
    clearCsrfToken();
    setMeData(null);
    return nextUrl;
  }, []);

  return (
    <AuthContext.Provider
      value={{
        meData,
        authConfigData,
        authReady,
        bootError,
        signIn,
        signOut,
        retryBoot,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function RequireAuth({ children }: { children: ReactNode }) {
  const { meData, authConfigData, authReady, bootError, signOut, retryBoot } =
    useAuth();
  const location = useLocation();

  if (!authReady) {
    return (
      <div
        style={{
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          backgroundColor: "var(--bg-page)",
          color: "var(--text-muted)",
          fontSize: "14px",
        }}
      >
        Connecting…
      </div>
    );
  }

  if (bootError) {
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
        <div className="card" style={{ width: "100%", maxWidth: "460px" }}>
          <ErrorBanner error={bootError} />
          <button type="button" className="btn-primary" onClick={retryBoot}>
            Retry
          </button>
        </div>
      </div>
    );
  }

  if (!meData) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  if (meData.roles.length === 0) {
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
          style={{ width: "100%", maxWidth: "440px", padding: "28px" }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "10px",
              marginBottom: "14px",
            }}
          >
            <span
              style={{
                width: "34px",
                height: "34px",
                borderRadius: "8px",
                backgroundColor: "var(--badge-amber-bg)",
                color: "var(--badge-amber-fg)",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <ShieldAlert size={18} />
            </span>
            <div>
              <div
                style={{
                  fontSize: "12px",
                  color: "var(--text-muted)",
                  fontWeight: 500,
                }}
              >
                {authConfigData?.org_name || BRANDING.name}
              </div>
              <h1
                style={{
                  margin: 0,
                  fontSize: "18px",
                  fontWeight: 700,
                  color: "var(--text-primary)",
                }}
              >
                No access yet, ask an admin
              </h1>
            </div>
          </div>

          <p
            style={{
              margin: "0 0 18px 0",
              fontSize: "13px",
              color: "var(--text-secondary)",
              lineHeight: 1.5,
            }}
          >
            You are signed in as{" "}
            <strong className="font-mono-code">
              {meData.email || meData.name}
            </strong>
            , but your account has not been assigned any application roles yet.
          </p>

          <button
            type="button"
            className="btn-secondary"
            onClick={() => void signOut()}
          >
            <LogOut size={14} />
            <span>Sign out</span>
          </button>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}
