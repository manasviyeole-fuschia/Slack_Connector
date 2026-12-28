import { createContext, useContext } from "react";
import type { AuthConfigResponse, MeResponse } from "../api";

export interface AuthContextValue {
  meData: MeResponse | null;
  authConfigData: AuthConfigResponse | null;
  authReady: boolean;
  bootError: unknown;
  signIn: (email: string, accessKey: string) => Promise<void>;
  signOut: () => Promise<string>;
  retryBoot: () => void;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
