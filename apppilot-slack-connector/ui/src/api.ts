export const API_BASE = (
  (import.meta.env.VITE_API_BASE as string | undefined)?.trim() || "/api"
).replace(/\/+$/, "");

export type BackendKind = "simulated" | "live";
export type PolicyMode = "live" | "dry_run_only" | string;
export type CapabilityKind = "read" | "write";
export type AccessTier = "read" | "operator" | "approval";
export type RiskLevel = "low" | "medium" | "high";
export type AppRole = "admin" | "operator" | "approver" | "viewer";

export type RunStatus =
  | "ok"
  | "noop"
  | "dry_run"
  | "needs_approval"
  | "denied"
  | "running"
  | "applied"
  | "rolled_back"
  | "failed";

export interface TargetSummary {
  name: string;
  backend: BackendKind;
  team_id: string | null;
  active: boolean;
  policy_mode: string | null;
}

export interface StatusResponse {
  connector: {
    id: string;
    name: string;
    version: string;
    phase: string;
    capabilities: number;
  };
  target: string;
  backend: BackendKind;
  policy_mode: PolicyMode;
  connection:
    | { ok: true; team: string; as: string }
    | { ok: false; error: string; code?: string };
  workspace: { team_id: string | null };
  pending_approvals: number;
  audit: { verified: boolean; broken_at_line: number | null };
  operations: {
    total: number;
    by_status: Record<string, number>;
  };
}

export interface GrantsInfo {
  required: string[];
  granted: string[] | null;
  missing: string[] | null;
  source: "slack" | "simulator" | "unknown" | "error";
  error: string | null;
  required_count?: number;
  granted_count?: number | null;
}

export interface SlackApprovalsStatus {
  enabled: boolean;
  interactive?: boolean;
  buttons_configured?: boolean;
  notifies_lab?: boolean;
  owner_display_name?: string | null;
  owner_name?: string | null;
}

export interface OverviewResponse {
  target: string;
  backend: BackendKind;
  title: string;
  workspace: {
    team_id: string | null;
    name?: string | null;
    url?: string | null;
  };
  connector: {
    id: string;
    name: string;
    version: string;
    phase: string;
  };
  health: {
    status: "Healthy" | "Degraded" | "Unreachable";
    error: string | null;
    last_read_at: string | null;
    last_read_age_s: number | null;
    freshness: string;
    errors_24h: number;
  };
  rate_budget: {
    writes_last_hour: number;
    max_writes_per_hour: number;
    percent: number;
    throttled_24h: number | null;
  };
  effective_permission: {
    read: string[];
    change: string[];
    ceiling: "Read only" | "Read and change" | string;
    policy_mode: string;
  };
  grants: GrantsInfo & {
    required_count: number;
    granted_count: number | null;
  };
  paused: boolean;
  pending_approvals: number;
  slack_approvals?: SlackApprovalsStatus;
}

export interface MatrixTargetRow {
  target: string;
  backend?: BackendKind;
  ok: boolean;
  error: string | null;
  required: string[];
  granted: string[] | null;
  ceiling: string | null;
  paused: boolean | null;
}

export interface MatrixResponse {
  targets: MatrixTargetRow[];
}

export interface MeAbilities {
  manage_access?: boolean;
  run_read: boolean;
  run_operator_tier: boolean;
  request_approval_tier: boolean;
  approve: boolean;
  pause: boolean;
  resume: boolean;
}

export interface MeResponse {
  type?: "user" | "service_token";
  user_id?: string | null;
  name: string | null;
  email: string | null;
  display_name: string | null;
  roles: AppRole[];
  manual_roles?: AppRole[];
  group_roles?: AppRole[];
  scopes?: string[];
  csrf_token?: string;
  can: MeAbilities;
}

export interface AuthConfigResponse {
  configured: boolean;
  missing: string[];
  org_name: string;
}

export interface CapabilityInputSchema {
  type: "string" | "boolean" | "integer";
  required?: boolean;
  description?: string;
  enum?: string[];
  maxLength?: number;
}

export interface Capability {
  name: string;
  description: string;
  kind: CapabilityKind;
  tier: AccessTier;
  risk: RiskLevel;
  approval_required: boolean;
  reversible: boolean;
  permissions: string[];
  inputs: Record<string, CapabilityInputSchema>;
}

export interface Operation {
  id: string;
  capability: string;
  tier: string;
  risk: string;
  status: string;
  result: "success" | "failed" | "denied" | "pending";
  target: string;
  verified: boolean | null;
  requested_by: string;
  created: string;
}

export interface SlackNotificationInfo {
  enabled: boolean;
  notified?: boolean;
  error?: string | null;
}

export interface ApprovalRequest {
  capability: string;
  summary: string;
  requester: string;
  created: number;
  approvers: string[];
  used: boolean;
  state: "waiting" | "approved" | "denied";
  inputs: Record<string, unknown> | null;
  slack?: SlackNotificationInfo;
}

export interface ApproveResponse {
  complete: boolean;
  token: string | null;
  requester: string | null;
  message: string;
}

export interface DenyResponse {
  denied: boolean;
  requester: string | null;
  message: string;
}

export interface AuditEntry {
  time: string;
  event: string;
  connector?: string;
  capability?: string;
  requester?: string;
  approver?: string;
  [key: string]: unknown;
}

export interface AuditResponse {
  verified: boolean;
  broken_at_line: number | null;
  entries: AuditEntry[];
}

export interface RunPayload {
  capability: string;
  inputs: Record<string, string | boolean | number>;
  apply: boolean;
  requester?: string;
  token?: string;
  limit?: number;
  target?: string;
}

export interface RunPlan {
  summary?: string;
  before?: unknown;
  after?: unknown;
  [key: string]: unknown;
}

export interface RunResponse {
  status: RunStatus;
  capability: string;
  message: string;
  data?: unknown;
  plan?: RunPlan;
  decision?: {
    outcome: string;
    reason: string;
    tier: string;
  };
  approval_request?: string;
}

export class ApiError extends Error {
  code?: string;
  httpStatus?: number;
  unreachable: boolean;

  constructor(
    message: string,
    options?: { code?: string; httpStatus?: number; unreachable?: boolean }
  ) {
    super(message);
    this.name = "ApiError";
    this.code = options?.code;
    this.httpStatus = options?.httpStatus;
    this.unreachable = Boolean(options?.unreachable);
  }
}

// In-memory only CSRF token and active target (sessions live in HttpOnly cookies).
let inMemoryCsrfToken = "";
let activeTarget = "";

const unauthorizedListeners = new Set<() => void>();

export function subscribeUnauthorized(listener: () => void): () => void {
  unauthorizedListeners.add(listener);
  return () => {
    unauthorizedListeners.delete(listener);
  };
}

export function setCsrfToken(token: string | undefined | null): void {
  inMemoryCsrfToken = (token ?? "").trim();
}

export function clearCsrfToken(): void {
  inMemoryCsrfToken = "";
}

export function getActiveTarget(): string {
  return activeTarget;
}

export function setActiveTarget(target: string): void {
  activeTarget = target.trim();
}

function withTargetQuery(
  path: string,
  targetOverride?: string,
  extraParams?: Record<string, string | number | boolean | undefined>
): string {
  const params = new URLSearchParams();
  const target = targetOverride ?? activeTarget;
  if (target) {
    params.set("target", target);
  }
  if (extraParams) {
    for (const [k, v] of Object.entries(extraParams)) {
      if (v !== undefined && v !== "") {
        params.set(k, String(v));
      }
    }
  }
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}

async function requestJson<T>(
  path: string,
  init?: {
    method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
    body?: Record<string, unknown>;
    skipAuthRedirect?: boolean;
  }
): Promise<T> {
  const method = init?.method ?? "GET";
  const url = `${API_BASE}${path}`;
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (method !== "GET" && inMemoryCsrfToken) {
    headers["X-CSRF-Token"] = inMemoryCsrfToken;
  }
  if (init?.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      credentials: "include",
      headers,
      body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
    });
  } catch {
    throw new ApiError(
      `Cannot reach the Slack connector API at ${API_BASE}`,
      { unreachable: true }
    );
  }

  let parsed: unknown = null;
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    if (response.status === 401 && !init?.skipAuthRedirect) {
      clearCsrfToken();
      unauthorizedListeners.forEach((listener) => listener());
    }
    const errObj =
      parsed && typeof parsed === "object"
        ? (parsed as { error?: unknown; code?: unknown })
        : null;
    const message =
      errObj && typeof errObj.error === "string" && errObj.error
        ? errObj.error
        : `Request failed with HTTP ${response.status}`;
    const code =
      errObj && typeof errObj.code === "string" ? errObj.code : undefined;
    throw new ApiError(message, { code, httpStatus: response.status });
  }

  if (parsed === null) {
    throw new ApiError(
      `Cannot reach the Slack connector API at ${API_BASE}`,
      { unreachable: true }
    );
  }

  return parsed as T;
}

export function targets(targetOverride?: string): Promise<TargetSummary[]> {
  return requestJson<TargetSummary[]>(withTargetQuery("/targets", targetOverride));
}

export function matrix(targetOverride?: string): Promise<MatrixResponse> {
  return requestJson<MatrixResponse>(withTargetQuery("/matrix", targetOverride));
}

export function overview(targetOverride?: string): Promise<OverviewResponse> {
  return requestJson<OverviewResponse>(
    withTargetQuery("/overview", targetOverride)
  );
}

export function grants(targetOverride?: string): Promise<GrantsInfo> {
  return requestJson<GrantsInfo>(withTargetQuery("/grants", targetOverride));
}

export function status(targetOverride?: string): Promise<StatusResponse> {
  return requestJson<StatusResponse>(withTargetQuery("/status", targetOverride));
}

export function authConfig(): Promise<AuthConfigResponse> {
  return requestJson<AuthConfigResponse>("/auth/config", {
    skipAuthRedirect: true,
  });
}

export function startSsoLogin(body: {
  return_to?: string;
  login_hint?: string;
}): Promise<{ authorize_url: string; state: string; return_to: string }> {
  return requestJson<{ authorize_url: string; state: string; return_to: string }>(
    "/auth/login",
    {
      method: "POST",
      body,
      skipAuthRedirect: true,
    }
  );
}

export async function logout(): Promise<{
  ok: boolean;
  logout_url?: string | null;
  redirect_to?: string;
}> {
  const res = await requestJson<{
    ok: boolean;
    logout_url?: string | null;
    redirect_to?: string;
  }>("/auth/logout", {
    method: "POST",
    body: {},
    skipAuthRedirect: true,
  });
  clearCsrfToken();
  return res;
}

export async function me(
  targetOverride?: string,
  opts?: { skipAuthRedirect?: boolean }
): Promise<MeResponse> {
  const res = await requestJson<MeResponse>(withTargetQuery("/me", targetOverride), {
    skipAuthRedirect: opts?.skipAuthRedirect,
  });
  if (res.csrf_token) {
    setCsrfToken(res.csrf_token);
  }
  return res;
}

export function capabilities(targetOverride?: string): Promise<Capability[]> {
  return requestJson<Capability[]>(
    withTargetQuery("/capabilities", targetOverride)
  );
}

export function operations(opts?: {
  terminal?: boolean;
  limit?: number;
  status?: string;
  target?: string;
}): Promise<Operation[]> {
  return requestJson<Operation[]>(
    withTargetQuery("/operations", opts?.target, {
      terminal: opts?.terminal ? 1 : undefined,
      limit: opts?.limit,
      status: opts?.status,
    })
  );
}

export function approvals(
  targetOverride?: string
): Promise<Record<string, ApprovalRequest>> {
  return requestJson<Record<string, ApprovalRequest>>(
    withTargetQuery("/approvals", targetOverride)
  );
}

export function approve(
  requestId: string,
  body?: { approver?: string; mfa?: boolean; target?: string }
): Promise<ApproveResponse> {
  const target = body?.target ?? activeTarget;
  const payload: Record<string, unknown> = {};
  if (body?.approver) payload.approver = body.approver;
  if (body?.mfa !== undefined) payload.mfa = Boolean(body.mfa);
  if (target) payload.target = target;
  return requestJson<ApproveResponse>(
    withTargetQuery(`/approvals/${encodeURIComponent(requestId)}/approve`, target),
    {
      method: "POST",
      body: payload,
    }
  );
}

export function denyApproval(
  requestId: string,
  body?: { target?: string }
): Promise<DenyResponse> {
  const target = body?.target ?? activeTarget;
  const payload: Record<string, unknown> = {};
  if (target) payload.target = target;
  return requestJson<DenyResponse>(
    withTargetQuery(`/approvals/${encodeURIComponent(requestId)}/deny`, target),
    {
      method: "POST",
      body: payload,
    }
  );
}

export function executeApproval(
  requestId: string,
  body?: { target?: string; requester?: string }
): Promise<RunResponse> {
  const target = body?.target ?? activeTarget;
  const payload: Record<string, unknown> = {};
  if (target) payload.target = target;
  if (body?.requester) payload.requester = body.requester;
  return requestJson<RunResponse>(
    withTargetQuery(`/approvals/${encodeURIComponent(requestId)}/execute`, target),
    {
      method: "POST",
      body: payload,
    }
  );
}

export function audit(
  tail = 50,
  targetOverride?: string
): Promise<AuditResponse> {
  return requestJson<AuditResponse>(
    withTargetQuery("/audit", targetOverride, { tail })
  );
}

export function run(payload: RunPayload): Promise<RunResponse> {
  const target = payload.target ?? activeTarget;
  const body: Record<string, unknown> = {
    capability: payload.capability,
    inputs: payload.inputs,
    apply: payload.apply,
  };
  if (payload.requester) body.requester = payload.requester;
  if (payload.token) body.token = payload.token;
  if (payload.limit !== undefined) body.limit = payload.limit;
  if (target) body.target = target;

  return requestJson<RunResponse>(withTargetQuery("/run", target), {
    method: "POST",
    body,
  });
}

export function pause(
  paused: boolean,
  targetOverride?: string
): Promise<{ paused: boolean }> {
  const target = targetOverride ?? activeTarget;
  const body: Record<string, unknown> = { paused };
  if (target) body.target = target;
  return requestJson<{ paused: boolean }>(withTargetQuery("/pause", target), {
    method: "POST",
    body,
  });
}

export function formatLocalDateTime(value: string | number): string {
  const date =
    typeof value === "number" ? new Date(value * 1000) : new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString();
}

export function formatLocalTimeHHMM(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function getHostFromUrl(url?: string | null): string | null {
  if (!url) return null;
  try {
    return new URL(url).host || null;
  } catch {
    return url.replace(/^https?:\/\//, "").replace(/\/.*$/, "") || null;
  }
}
