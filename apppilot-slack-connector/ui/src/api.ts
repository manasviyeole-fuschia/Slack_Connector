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
  mode: "key";
  sso_enabled: boolean;
  configured: boolean;
  missing: string[];
  missing_named?: string[];
  error?: string | null;
  org_name?: string;
}

export interface KeyLoginResponse {
  ok: boolean;
  email: string;
  display_name: string;
  roles: AppRole[];
  csrf_token: string;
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

export async function loginWithKey(body: {
  email: string;
  access_key: string;
}): Promise<KeyLoginResponse> {
  const res = await requestJson<KeyLoginResponse>("/auth/login", {
    method: "POST",
    body,
    skipAuthRedirect: true,
  });
  if (res.csrf_token) {
    setCsrfToken(res.csrf_token);
  }
  return res;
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

// ---- Stage (d): Typed Slack Connector Wizard/Live & Settings > Access Contracts ----

export type SlackInstallMode = "consent_workspace" | "consent_org";

export interface SlackCapabilityScopeRow {
  capability: string;
  kind: CapabilityKind;
  tier: AccessTier;
  methods: string[];
  scopes: string[];
  token_type: string;
  plan: string;
  default_enabled: boolean;
  hidden_by_default: boolean;
  notes: string;
}

export interface SlackPermissionGroup {
  id: string;
  label: string;
  kind: "read" | "write" | "admin";
  scopes: string[];
  token_type: string;
  plan: string;
  default_enabled: boolean;
  hidden_by_default: boolean;
  capabilities: string[];
}

export interface SlackOAuthConfigStatus {
  configured: boolean;
  missing: string[];
}

export interface SlackTestStep {
  id: string;
  label: string;
  ok: boolean;
  detail: string;
}

export interface SlackTestSummary {
  ok: boolean;
  steps: SlackTestStep[];
  checked_at?: number;
  counts?: {
    users?: number;
    groups?: number;
    duration_ms?: number;
  };
}

export interface SlackConnectionRecord {
  id: string;
  org_id: string;
  app_type: string;
  target: string;
  workspace_id: string | null;
  workspace_name: string | null;
  workspace_url: string | null;
  install_mode: SlackInstallMode;
  credential_storage: string;
  status: "pending" | "active" | "disconnected" | "error" | string;
  has_token: boolean;
  token_expires_at: number | null;
  rotation_enabled: boolean;
  last_refreshed_at: number | null;
  reauth_days: number;
  notify_group: string;
  scopes: string[];
  alerts_channel_enabled: boolean;
  deactivate_enabled: boolean;
  test_summary: SlackTestSummary | null;
  connected_by_user_id: string | null;
  created_at: number;
  updated_at: number;
}

export interface ConnectorLimitsRecord {
  org_id: string;
  target: string;
  max_writes_per_hour: number;
  ceiling: "Read only" | "Read and change";
  paused: boolean;
  updated_by: string | null;
  updated_at: number | null;
}

export interface SlackConnectorCatalogResponse {
  capabilities: SlackCapabilityScopeRow[];
  permission_groups: SlackPermissionGroup[];
  default_read_scopes: string[];
}

export interface SlackPendingConnectorRequest {
  id: string;
  capability: string;
  summary: string;
  requester_name: string;
  status: string;
  created_at: number;
}

export interface SlackConnectorStateResponse {
  target: string;
  env_slack_configured: boolean;
  workspace: {
    team_id: string | null;
    name?: string | null;
    url?: string | null;
  };
  health: {
    status: "Healthy" | "Degraded" | "Unreachable";
    error: string | null;
  };
  grants: GrantsInfo;
  connection: SlackConnectionRecord | null;
  all_connections: SlackConnectionRecord[];
  limits: ConnectorLimitsRecord;
  catalog: SlackCapabilityScopeRow[];
  permission_groups: SlackPermissionGroup[];
  default_read_scopes: string[];
  pending_connector_requests: SlackPendingConnectorRequest[];
}

export interface SaveSlackConfigPayload {
  target?: string;
  install_mode: SlackInstallMode;
  scopes: string[];
  alerts_channel_enabled: boolean;
  deactivate_enabled: boolean;
  reauth_days?: number;
  notify_group?: string;
  limits?: {
    max_writes_per_hour?: number;
    ceiling?: "Read only" | "Read and change";
    paused?: boolean;
  };
}

export interface OrganizationRecord {
  id: string;
  slug: string;
  name: string;
  domain: string | null;
  requester_cannot_approve_own: boolean;
}

export interface AccessUserRecord {
  id: string;
  email: string;
  display_name: string | null;
  status: string;
  roles: AppRole[];
  manual_roles: AppRole[];
  group_roles: AppRole[];
}

export interface IdpGroupMappingRecord {
  id: string;
  idp_group: string;
  role: AppRole;
  created_by: string;
  created_at: number;
}

export interface ServiceTokenRecord {
  id: string;
  name: string;
  scopes: string[];
  created_by: string;
  created_at: number;
  revoked_at: number | null;
  last_used_at: number | null;
}

export interface AccessSettingsResponse {
  org: OrganizationRecord;
  users: AccessUserRecord[];
  group_mappings: IdpGroupMappingRecord[];
  service_tokens: ServiceTokenRecord[];
}

export function slackCatalog(): Promise<SlackConnectorCatalogResponse> {
  return requestJson<SlackConnectorCatalogResponse>("/connectors/slack/catalog");
}

export function slackState(
  targetOverride?: string
): Promise<SlackConnectorStateResponse> {
  return requestJson<SlackConnectorStateResponse>(
    withTargetQuery("/connectors/slack/state", targetOverride)
  );
}

export function requestSlackConnector(payload: {
  target?: string;
  reason?: string;
}): Promise<{ request: SlackPendingConnectorRequest; message: string }> {
  const target = payload.target ?? activeTarget;
  return requestJson<{ request: SlackPendingConnectorRequest; message: string }>(
    withTargetQuery("/connectors/slack/request", target),
    {
      method: "POST",
      body: { target, reason: payload.reason ?? "" },
    }
  );
}

export function saveSlackConfig(
  payload: SaveSlackConfigPayload
): Promise<{ connection: SlackConnectionRecord; limits: ConnectorLimitsRecord }> {
  const target = payload.target ?? activeTarget;
  return requestJson<{
    connection: SlackConnectionRecord;
    limits: ConnectorLimitsRecord;
  }>(withTargetQuery("/connectors/slack/config", target), {
    method: "POST",
    body: { ...payload, target },
  });
}

export interface SlackTestResponse {
  ok: boolean;
  steps: SlackTestStep[];
  workspace?: {
    team_id: string | null;
    name?: string | null;
    url?: string | null;
  };
  grants?: GrantsInfo;
}

export function testSlackConnector(
  targetOverride?: string
): Promise<SlackTestResponse> {
  const target = targetOverride ?? activeTarget;
  return requestJson<SlackTestResponse>(
    withTargetQuery("/connectors/slack/test", target),
    {
      method: "POST",
      body: { target },
    }
  );
}

export function activateSlackConnector(
  targetOverride?: string
): Promise<{ activated: boolean; connection: SlackConnectionRecord }> {
  const target = targetOverride ?? activeTarget;
  return requestJson<{
    activated: boolean;
    connection: SlackConnectionRecord;
  }>(withTargetQuery("/connectors/slack/activate", target), {
    method: "POST",
    body: { target },
  });
}

export function disconnectSlackConnector(
  targetOverride?: string
): Promise<{ disconnected: boolean; target: string }> {
  const target = targetOverride ?? activeTarget;
  return requestJson<{ disconnected: boolean; target: string }>(
    withTargetQuery("/connectors/slack/disconnect", target),
    {
      method: "POST",
      body: { target },
    }
  );
}

export function accessSettings(): Promise<AccessSettingsResponse> {
  return requestJson<AccessSettingsResponse>("/settings/access");
}

export function updateOrgSettings(
  requesterCannotApproveOwn: boolean
): Promise<OrganizationRecord> {
  return requestJson<OrganizationRecord>("/settings/access", {
    method: "PATCH",
    body: { requester_cannot_approve_own: requesterCannotApproveOwn },
  });
}

export function upsertAccessUser(payload: {
  email: string;
  display_name?: string;
  roles?: AppRole[];
}): Promise<AccessUserRecord> {
  return requestJson<AccessUserRecord>("/settings/access/users", {
    method: "POST",
    body: payload,
  });
}

export function setUserRoles(
  userId: string,
  roles: AppRole[]
): Promise<AccessUserRecord> {
  return requestJson<AccessUserRecord>(
    `/settings/access/users/${encodeURIComponent(userId)}/roles`,
    {
      method: "PUT",
      body: { roles },
    }
  );
}

export function addGroupMapping(payload: {
  idp_group: string;
  role: AppRole;
}): Promise<IdpGroupMappingRecord> {
  return requestJson<IdpGroupMappingRecord>("/settings/access/groups", {
    method: "POST",
    body: payload,
  });
}

export function removeGroupMapping(
  mappingId: string
): Promise<{ deleted: boolean }> {
  return requestJson<{ deleted: boolean }>(
    `/settings/access/groups/${encodeURIComponent(mappingId)}`,
    {
      method: "DELETE",
    }
  );
}

export function createServiceToken(payload: {
  name: string;
  scopes: string[];
}): Promise<{ token: string; record: ServiceTokenRecord }> {
  return requestJson<{ token: string; record: ServiceTokenRecord }>(
    "/settings/access/tokens",
    {
      method: "POST",
      body: payload,
    }
  );
}

export function revokeServiceToken(
  tokenId: string
): Promise<ServiceTokenRecord> {
  return requestJson<ServiceTokenRecord>(
    `/settings/access/tokens/${encodeURIComponent(tokenId)}/revoke`,
    {
      method: "POST",
      body: {},
    }
  );
}
