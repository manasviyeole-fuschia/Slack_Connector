import { useCallback, useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import {
  Check,
  Copy,
  KeyRound,
  Lock,
  Plus,
  Shield,
  Trash2,
  UserPlus,
} from "lucide-react";
import {
  accessSettings,
  addGroupMapping,
  createServiceToken,
  formatLocalDateTime,
  removeGroupMapping,
  revokeServiceToken,
  setUserRoles,
  updateOrgSettings,
  upsertAccessUser,
  type AccessSettingsResponse,
  type AppRole,
} from "../api";
import { ErrorBanner } from "../components/ErrorBanner";
import type { ShellOutletContext } from "../components/Shell";

const ALL_ROLES: AppRole[] = ["admin", "approver", "operator", "viewer"];
const TOKEN_SCOPES = ["read", "run:operator", "request:approval"];

export function SettingsAccessPage() {
  const { meData, refreshTick, refreshAll } =
    useOutletContext<ShellOutletContext>();
  const isAdmin = Boolean(meData?.roles?.includes("admin"));

  const [data, setData] = useState<AccessSettingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<unknown>(null);
  const [banner, setBanner] = useState<string | null>(null);

  // Role edits map: userId -> AppRole[]
  const [draftRoles, setDraftRoles] = useState<Record<string, AppRole[]>>({});
  const [busyUserId, setBusyUserId] = useState<string | null>(null);

  // New user form
  const [newEmail, setNewEmail] = useState("");
  const [newDisplayName, setNewDisplayName] = useState("");
  const [newUserRoles, setNewUserRoles] = useState<AppRole[]>(["viewer"]);
  const [addingUser, setAddingUser] = useState(false);

  // Group mapping form
  const [idpGroup, setIdpGroup] = useState("");
  const [groupRole, setGroupRole] = useState<AppRole>("operator");
  const [addingGroup, setAddingGroup] = useState(false);

  // Service token form
  const [tokenName, setTokenName] = useState("");
  const [tokenScopes, setTokenScopes] = useState<string[]>(["read"]);
  const [creatingToken, setCreatingToken] = useState(false);
  const [issuedToken, setIssuedToken] = useState<string | null>(null);
  const [copiedToken, setCopiedToken] = useState(false);
  const [manualReloadTick, setManualReloadTick] = useState(0);

  const load = useCallback(() => {
    setManualReloadTick((n) => n + 1);
  }, []);

  useEffect(() => {
    let active = true;
    if (!isAdmin) {
      Promise.resolve().then(() => {
        if (active) setLoading(false);
      });
      return () => {
        active = false;
      };
    }
    accessSettings()
      .then((res) => {
        if (!active) return;
        setData(res);
        const nextDraft: Record<string, AppRole[]> = {};
        for (const u of res.users) {
          nextDraft[u.id] = u.manual_roles;
        }
        setDraftRoles(nextDraft);
        setErr(null);
      })
      .catch((e) => {
        if (active) setErr(e);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [isAdmin, refreshTick, manualReloadTick]);

  if (!isAdmin) {
    return (
      <div className="ref-card" style={{ display: "flex", gap: "12px", alignItems: "flex-start" }}>
        <Lock size={20} color="#6b7280" style={{ marginTop: "2px", flexShrink: 0 }} />
        <div>
          <h1 style={{ margin: 0, fontSize: "18px", fontWeight: 700 }}>
            Access settings require Admin role
          </h1>
          <p style={{ margin: "6px 0 0", fontSize: "13px", color: "var(--text-secondary)" }}>
            You are signed in as{" "}
            <strong>{meData?.display_name || "Local user"}</strong>. Ask an
            administrator to manage user roles, IdP group mappings, or service
            tokens.
          </p>
        </div>
      </div>
    );
  }

  const toggleDraftRole = (userId: string, role: AppRole) => {
    setDraftRoles((prev) => {
      const cur = new Set(prev[userId] ?? []);
      if (cur.has(role)) cur.delete(role);
      else cur.add(role);
      return { ...prev, [userId]: Array.from(cur) };
    });
  };

  const handleSaveUserRoles = async (userId: string) => {
    setBusyUserId(userId);
    setErr(null);
    setBanner(null);
    try {
      await setUserRoles(userId, draftRoles[userId] ?? []);
      setBanner("User roles updated.");
      await load();
      refreshAll();
    } catch (e) {
      setErr(e);
    } finally {
      setBusyUserId(null);
    }
  };

  const handleAddUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newEmail.trim()) return;
    setAddingUser(true);
    setErr(null);
    setBanner(null);
    try {
      await upsertAccessUser({
        email: newEmail.trim(),
        display_name: newDisplayName.trim() || undefined,
        roles: newUserRoles,
      });
      setNewEmail("");
      setNewDisplayName("");
      setNewUserRoles(["viewer"]);
      setBanner("User saved.");
      await load();
    } catch (e) {
      setErr(e);
    } finally {
      setAddingUser(false);
    }
  };

  const handleToggleSelfApproval = async (checked: boolean) => {
    setErr(null);
    setBanner(null);
    try {
      await updateOrgSettings(checked);
      setBanner("Approval guardrail setting updated.");
      await load();
    } catch (e) {
      setErr(e);
    }
  };

  const handleAddGroup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!idpGroup.trim()) return;
    setAddingGroup(true);
    setErr(null);
    try {
      await addGroupMapping({ idp_group: idpGroup.trim(), role: groupRole });
      setIdpGroup("");
      setBanner("IdP group mapping added.");
      await load();
    } catch (e) {
      setErr(e);
    } finally {
      setAddingGroup(false);
    }
  };

  const handleDeleteGroup = async (id: string) => {
    setErr(null);
    try {
      await removeGroupMapping(id);
      setBanner("IdP group mapping removed.");
      await load();
    } catch (e) {
      setErr(e);
    }
  };

  const handleCreateToken = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!tokenName.trim()) return;
    setCreatingToken(true);
    setErr(null);
    setIssuedToken(null);
    setCopiedToken(false);
    try {
      const res = await createServiceToken({
        name: tokenName.trim(),
        scopes: tokenScopes,
      });
      setIssuedToken(res.token);
      setTokenName("");
      setBanner(`Created service token "${res.record.name}".`);
      await load();
    } catch (e) {
      setErr(e);
    } finally {
      setCreatingToken(false);
    }
  };

  const handleRevokeToken = async (id: string) => {
    setErr(null);
    try {
      await revokeServiceToken(id);
      setBanner("Service token revoked.");
      await load();
    } catch (e) {
      setErr(e);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "18px" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "10px" }}>
        <div>
          <h1 style={{ margin: 0, fontSize: "22px", fontWeight: 700 }}>
            Settings &gt; Access
          </h1>
          <div style={{ marginTop: "4px", fontSize: "13px", color: "var(--text-secondary)" }}>
            Assign RBAC roles, configure approval guardrails, map identity
            provider groups, and manage service tokens.
          </div>
        </div>
      </div>

      <ErrorBanner error={err} />

      {banner && (
        <div className="ref-authok-banner" role="status">
          <span style={{ fontSize: "13px", fontWeight: 600, color: "#166534" }}>
            {banner}
          </span>
        </div>
      )}

      {loading && !data ? (
        <div className="ref-card" style={{ fontSize: "13px", color: "var(--text-muted)" }}>
          Loading access settings...
        </div>
      ) : null}

      {data && (
        <>
          {/* Guardrail Policy */}
          <div className="ref-card" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "14px", flexWrap: "wrap" }}>
            <div>
              <h2 style={{ margin: 0, fontSize: "15px", fontWeight: 700, display: "flex", alignItems: "center", gap: "8px" }}>
                <Shield size={16} color="#1d4ed8" /> Approval guardrails
              </h2>
              <div style={{ marginTop: "4px", fontSize: "13px", color: "var(--text-secondary)" }}>
                Block requesters from approving their own Slack write requests
                (enforced on server and Socket Mode buttons).
              </div>
            </div>
            <label style={{ display: "inline-flex", alignItems: "center", gap: "8px", fontSize: "13px", fontWeight: 600, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={data.org.requester_cannot_approve_own}
                onChange={(e) => handleToggleSelfApproval(e.target.checked)}
              />
              Requester can&apos;t approve their own request
            </label>
          </div>

          {/* Users & Manual Roles */}
          <div className="ref-card" style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
            <h2 style={{ margin: 0, fontSize: "16px", fontWeight: 700 }}>
              Users &amp; roles ({data.users.length})
            </h2>

            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>User</th>
                    <th>Status</th>
                    <th>Group roles</th>
                    <th>Manual roles</th>
                    <th>Save</th>
                  </tr>
                </thead>
                <tbody>
                  {data.users.map((u) => {
                    const currentManual = draftRoles[u.id] ?? u.manual_roles;
                    return (
                      <tr key={u.id}>
                        <td>
                          <div style={{ fontWeight: 600 }}>
                            {u.display_name || u.email}
                          </div>
                          <div className="mono" style={{ fontSize: "12px", color: "var(--text-muted)" }}>
                            {u.email}
                          </div>
                        </td>
                        <td>
                          <span className={u.status === "active" ? "badge badge-green" : "badge badge-red"}>
                            {u.status}
                          </span>
                        </td>
                        <td>
                          {u.group_roles.length > 0 ? (
                            <div style={{ display: "flex", gap: "4px", flexWrap: "wrap" }}>
                              {u.group_roles.map((r) => (
                                <span key={r} className="badge badge-grey">
                                  {r}
                                </span>
                              ))}
                            </div>
                          ) : (
                            <span style={{ color: "var(--text-muted)" }}>-</span>
                          )}
                        </td>
                        <td>
                          <div style={{ display: "flex", flexWrap: "wrap", gap: "10px" }}>
                            {ALL_ROLES.map((r) => (
                              <label
                                key={r}
                                style={{
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: "5px",
                                  fontSize: "12px",
                                  cursor: "pointer",
                                }}
                              >
                                <input
                                  type="checkbox"
                                  checked={currentManual.includes(r)}
                                  onChange={() => toggleDraftRole(u.id, r)}
                                />
                                {r}
                              </label>
                            ))}
                          </div>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="btn-secondary"
                            disabled={busyUserId === u.id}
                            onClick={() => handleSaveUserRoles(u.id)}
                          >
                            {busyUserId === u.id ? "Saving..." : "Save roles"}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {data.users.length === 0 && (
                    <tr>
                      <td colSpan={5} style={{ textAlign: "center", color: "var(--text-muted)", padding: "20px" }}>
                        No users found yet.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            <form
              onSubmit={handleAddUser}
              style={{
                paddingTop: "12px",
                borderTop: "1px solid var(--border-default)",
                display: "flex",
                alignItems: "flex-end",
                flexWrap: "wrap",
                gap: "10px",
              }}
            >
              <label style={{ fontSize: "12px", fontWeight: 600 }}>
                Email
                <input
                  type="email"
                  required
                  value={newEmail}
                  onChange={(e) => setNewEmail(e.target.value)}
                  placeholder="user@alias.id"
                  style={{
                    display: "block",
                    marginTop: "4px",
                    height: "34px",
                    padding: "0 10px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-default)",
                  }}
                />
              </label>
              <label style={{ fontSize: "12px", fontWeight: 600 }}>
                Display name
                <input
                  type="text"
                  value={newDisplayName}
                  onChange={(e) => setNewDisplayName(e.target.value)}
                  placeholder="Optional"
                  style={{
                    display: "block",
                    marginTop: "4px",
                    height: "34px",
                    padding: "0 10px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-default)",
                  }}
                />
              </label>
              <div style={{ display: "flex", gap: "8px", paddingBottom: "8px" }}>
                {ALL_ROLES.map((r) => (
                  <label key={r} style={{ fontSize: "12px", display: "inline-flex", alignItems: "center", gap: "4px" }}>
                    <input
                      type="checkbox"
                      checked={newUserRoles.includes(r)}
                      onChange={() =>
                        setNewUserRoles((prev) =>
                          prev.includes(r)
                            ? prev.filter((x) => x !== r)
                            : [...prev, r]
                        )
                      }
                    />
                    {r}
                  </label>
                ))}
              </div>
              <button type="submit" className="btn-secondary" disabled={addingUser}>
                <UserPlus size={14} /> {addingUser ? "Adding..." : "Add user"}
              </button>
            </form>
          </div>

          {/* IdP Group Mappings */}
          <div className="ref-card" style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
            <h2 style={{ margin: 0, fontSize: "16px", fontWeight: 700 }}>
              Identity provider group mappings ({data.group_mappings.length})
            </h2>
            {data.group_mappings.length > 0 ? (
              <div style={{ overflowX: "auto" }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>IdP group</th>
                      <th>Granted role</th>
                      <th>Created by</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.group_mappings.map((g) => (
                      <tr key={g.id}>
                        <td className="mono">{g.idp_group}</td>
                        <td>
                          <span className="badge badge-blue">{g.role}</span>
                        </td>
                        <td>{g.created_by}</td>
                        <td style={{ textAlign: "right" }}>
                          <button
                            type="button"
                            className="btn-secondary"
                            aria-label={`Remove mapping ${g.idp_group}`}
                            onClick={() => handleDeleteGroup(g.id)}
                          >
                            <Trash2 size={14} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div style={{ fontSize: "13px", color: "var(--text-muted)" }}>
                No IdP group mappings configured yet.
              </div>
            )}

            <form onSubmit={handleAddGroup} style={{ display: "flex", flexWrap: "wrap", gap: "10px", alignItems: "flex-end" }}>
              <label style={{ fontSize: "12px", fontWeight: 600 }}>
                IdP group name
                <input
                  type="text"
                  required
                  value={idpGroup}
                  onChange={(e) => setIdpGroup(e.target.value)}
                  placeholder="IT Admins"
                  style={{
                    display: "block",
                    marginTop: "4px",
                    height: "34px",
                    padding: "0 10px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-default)",
                  }}
                />
              </label>
              <label style={{ fontSize: "12px", fontWeight: 600 }}>
                Role
                <select
                  value={groupRole}
                  onChange={(e) => setGroupRole(e.target.value as AppRole)}
                  style={{
                    display: "block",
                    marginTop: "4px",
                    height: "34px",
                    padding: "0 10px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-default)",
                    backgroundColor: "#ffffff",
                  }}
                >
                  {ALL_ROLES.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </label>
              <button type="submit" className="btn-secondary" disabled={addingGroup}>
                <Plus size={14} /> {addingGroup ? "Adding..." : "Map group"}
              </button>
            </form>
          </div>

          {/* Service Tokens */}
          <div className="ref-card" style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
            <h2 style={{ margin: 0, fontSize: "16px", fontWeight: 700, display: "flex", alignItems: "center", gap: "8px" }}>
              <KeyRound size={16} color="#1d4ed8" /> Scoped service tokens (
              {data.service_tokens.length})
            </h2>
            <div style={{ fontSize: "13px", color: "var(--text-secondary)" }}>
              Service tokens are stored hashed, audited under their token name,
              and can never approve or execute approval-tier actions.
            </div>

            {issuedToken && (
              <div className="ref-authok-banner" role="status">
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: "12px", fontWeight: 700, color: "#166534" }}>
                    Copy this service token now — it will not be shown again:
                  </div>
                  <div className="mono" style={{ fontSize: "12px", marginTop: "4px", wordBreak: "break-all" }}>
                    {issuedToken}
                  </div>
                </div>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    navigator.clipboard?.writeText(issuedToken).catch(() => {});
                    setCopiedToken(true);
                  }}
                >
                  {copiedToken ? <Check size={14} /> : <Copy size={14} />}
                  {copiedToken ? "Copied" : "Copy"}
                </button>
              </div>
            )}

            {data.service_tokens.length > 0 && (
              <div style={{ overflowX: "auto" }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Name</th>
                      <th>Scopes</th>
                      <th>Created by</th>
                      <th>Status</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.service_tokens.map((tok) => (
                      <tr key={tok.id}>
                        <td className="mono" style={{ fontWeight: 600 }}>
                          {tok.name}
                        </td>
                        <td className="mono" style={{ fontSize: "12px" }}>
                          {tok.scopes.join(", ")}
                        </td>
                        <td>{tok.created_by}</td>
                        <td>
                          {tok.revoked_at ? (
                            <span className="badge badge-red">
                              Revoked {formatLocalDateTime(tok.revoked_at)}
                            </span>
                          ) : (
                            <span className="badge badge-green">Active</span>
                          )}
                        </td>
                        <td style={{ textAlign: "right" }}>
                          {!tok.revoked_at && (
                            <button
                              type="button"
                              className="btn-secondary"
                              onClick={() => handleRevokeToken(tok.id)}
                            >
                              Revoke
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <form onSubmit={handleCreateToken} style={{ display: "flex", flexWrap: "wrap", gap: "10px", alignItems: "flex-end" }}>
              <label style={{ fontSize: "12px", fontWeight: 600 }}>
                Token name
                <input
                  type="text"
                  required
                  value={tokenName}
                  onChange={(e) => setTokenName(e.target.value)}
                  placeholder="ci-readonly"
                  style={{
                    display: "block",
                    marginTop: "4px",
                    height: "34px",
                    padding: "0 10px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-default)",
                  }}
                />
              </label>
              <div style={{ display: "flex", gap: "10px", paddingBottom: "8px" }}>
                {TOKEN_SCOPES.map((sc) => (
                  <label key={sc} style={{ fontSize: "12px", display: "inline-flex", alignItems: "center", gap: "4px" }}>
                    <input
                      type="checkbox"
                      checked={tokenScopes.includes(sc)}
                      onChange={() =>
                        setTokenScopes((prev) =>
                          prev.includes(sc)
                            ? prev.filter((x) => x !== sc)
                            : [...prev, sc]
                        )
                      }
                    />
                    <span className="mono">{sc}</span>
                  </label>
                ))}
              </div>
              <button type="submit" className="btn-secondary" disabled={creatingToken}>
                <Plus size={14} />{" "}
                {creatingToken ? "Creating..." : "Create token"}
              </button>
            </form>
          </div>
        </>
      )}
    </div>
  );
}
