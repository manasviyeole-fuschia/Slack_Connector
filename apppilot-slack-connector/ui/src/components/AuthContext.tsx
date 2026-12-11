import {
  useCallback,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { Navigate, useLocation } from "react-router-dom";
import {
  ApiError,
  clearApiKey,
  getApiKey,
  me as fetchMeApi,
  setApiKey,
  subscribeUnauthorized,
  type MeResponse,
} from "../api";
import { AuthContext, useAuth } from "./authStore";
import { ErrorBanner } from "./ErrorBanner";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [meData, setMeData] = useState<MeResponse | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [requiresAuth, setRequiresAuth] = useState(false);
  const [bootError, setBootError] = useState<unknown>(null);
  const [probeTick, setProbeTick] = useState(0);

  const retryBoot = useCallback(() => {
    setAuthReady(false);
    setBootError(null);
    setProbeTick((n) => n + 1);
  }, []);

  useEffect(() => {
    let active = true;
    fetchMeApi(undefined, { skipAuthRedirect: true })
      .then((res) => {
        if (!active) return;
        setMeData(res);
        setRequiresAuth(res.role !== "open");
        setBootError(null);
        setAuthReady(true);
      })
      .catch((err) => {
        if (!active) return;
        if (err instanceof ApiError && err.httpStatus === 401) {
          clearApiKey();
          setMeData(null);
          setRequiresAuth(true);
          setBootError(null);
        } else {
          setMeData(null);
          setRequiresAuth(false);
          setBootError(err);
        }
        setAuthReady(true);
      });
    return () => {
      active = false;
    };
  }, [probeTick]);

  useEffect(() => {
    return subscribeUnauthorized(() => {
      clearApiKey();
      setMeData(null);
      setRequiresAuth(true);
    });
  }, []);

  const signIn = useCallback(async (key: string): Promise<MeResponse> => {
    setApiKey(key);
    try {
      const res = await fetchMeApi(undefined, { skipAuthRedirect: true });
      setMeData(res);
      setRequiresAuth(res.role !== "open");
      setBootError(null);
      setAuthReady(true);
      return res;
    } catch (err) {
      clearApiKey();
      setMeData(null);
      if (err instanceof ApiError && err.httpStatus === 401) {
        setRequiresAuth(true);
        throw new Error("That key isn't recognised.");
      }
      throw err;
    }
  }, []);

  const signOut = useCallback(() => {
    clearApiKey();
    setMeData(null);
    setRequiresAuth(true);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        meData,
        authReady,
        requiresAuth,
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
  const { meData, authReady, requiresAuth, bootError, retryBoot } = useAuth();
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

  if (!meData || (requiresAuth && !getApiKey())) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  return <>{children}</>;
}
