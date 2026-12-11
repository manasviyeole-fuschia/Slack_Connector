import { createContext, useContext } from "react";
import type { MeResponse } from "../api";

export interface AuthContextValue {
  meData: MeResponse | null;
  authReady: boolean;
  requiresAuth: boolean;
  bootError: unknown;
  signIn: (key: string) => Promise<MeResponse>;
  signOut: () => void;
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
