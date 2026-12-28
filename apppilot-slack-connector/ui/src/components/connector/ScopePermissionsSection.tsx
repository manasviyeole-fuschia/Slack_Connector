import { AlertTriangle } from "lucide-react";
import type {
  SlackCapabilityScopeRow,
  SlackInstallMode,
  SlackPermissionGroup,
} from "../../api";
import { AccessBadge, KindBadge } from "../Badges";

interface ScopePermissionsSectionProps {
  catalog: SlackCapabilityScopeRow[];
  permissionGroups: SlackPermissionGroup[];
  scopes: string[];
  installMode: SlackInstallMode;
  alertsChannelEnabled: boolean;
  deactivateEnabled: boolean;
  disabled?: boolean;
  onChangeScopes: (next: string[]) => void;
  onChangeAlertsEnabled: (val: boolean) => void;
  onChangeDeactivateEnabled: (val: boolean) => void;
}

export function ScopePermissionsSection({
  catalog,
  permissionGroups,
  scopes,
  installMode,
  alertsChannelEnabled,
  deactivateEnabled,
  disabled = false,
  onChangeScopes,
  onChangeAlertsEnabled,
  onChangeDeactivateEnabled,
}: ScopePermissionsSectionProps) {
  const scopeSet = new Set(scopes);
  const standardGroups = permissionGroups.filter((g) => !g.hidden_by_default);
  const hiddenAdminGroups = permissionGroups.filter((g) => g.hidden_by_default);

  const toggleGroup = (grp: SlackPermissionGroup, enabled: boolean) => {
    const next = new Set(scopes);
    for (const s of grp.scopes) {
      if (enabled) next.add(s);
      else next.delete(s);
    }
    if (grp.id === "write_alerts") {
      onChangeAlertsEnabled(enabled);
    }
    if (grp.id === "admin_lifecycle") {
      onChangeDeactivateEnabled(enabled);
    }
    onChangeScopes(Array.from(next).sort());
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
      <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
        {standardGroups.map((grp) => {
          const isAlertGroup = grp.id === "write_alerts";
          const checked = isAlertGroup
            ? alertsChannelEnabled && grp.scopes.every((s) => scopeSet.has(s))
            : grp.scopes.every((s) => scopeSet.has(s));

          return (
            <label
              key={grp.id}
              style={{
                display: "flex",
                alignItems: "flex-start",
                justifyContent: "space-between",
                gap: "12px",
                padding: "10px 12px",
                border: "1px solid var(--border-default)",
                borderRadius: "8px",
                backgroundColor: checked ? "#f8fafc" : "#ffffff",
                cursor: disabled ? "not-allowed" : "pointer",
              }}
            >
              <span style={{ display: "flex", alignItems: "flex-start", gap: "10px" }}>
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={disabled}
                  onChange={(e) => toggleGroup(grp, e.target.checked)}
                  style={{ marginTop: "3px" }}
                />
                <span>
                  <span
                    style={{
                      display: "block",
                      fontSize: "13px",
                      fontWeight: 600,
                      color: "var(--text-primary)",
                    }}
                  >
                    {grp.label}
                  </span>
                  <span
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: "6px",
                      marginTop: "4px",
                      fontSize: "12px",
                      color: "var(--text-muted)",
                    }}
                  >
                    <span className="mono">{grp.scopes.join(", ")}</span>
                    <span>· {grp.token_type} token</span>
                    <span>· {grp.plan}</span>
                  </span>
                </span>
              </span>
              <KindBadge kind={grp.kind === "read" ? "read" : "write"} />
            </label>
          );
        })}
      </div>

      {hiddenAdminGroups.length > 0 && (
        <details
          style={{
            border: "1px solid var(--border-default)",
            borderRadius: "8px",
            padding: "10px 12px",
            backgroundColor: "#fffbeb",
          }}
        >
          <summary
            style={{
              cursor: "pointer",
              fontSize: "13px",
              fontWeight: 600,
              color: "#92400e",
              display: "flex",
              alignItems: "center",
              gap: "8px",
            }}
          >
            <AlertTriangle size={15} />
            Advanced: Deactivate &amp; reactivate users (hidden by default)
          </summary>
          <div style={{ marginTop: "10px", display: "flex", flexDirection: "column", gap: "8px" }}>
            <div style={{ fontSize: "12px", color: "#78350f", lineHeight: 1.5 }}>
              Account deactivation uses Slack SCIM endpoints (<code>admin</code> scope), which require a{" "}
              <strong>User token (xoxp-) ONLY</strong> and an <strong>Org-wide Admin install</strong> on
              Slack Business+ or Enterprise Grid. Changing scopes requires Slack re-approval.
            </div>
            {hiddenAdminGroups.map((grp) => {
              const orgAllowed = installMode === "consent_org";
              const checked =
                orgAllowed &&
                deactivateEnabled &&
                grp.scopes.every((s) => scopeSet.has(s));
              return (
                <label
                  key={grp.id}
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: "10px",
                    padding: "8px 10px",
                    borderRadius: "6px",
                    border: "1px solid #fde68a",
                    backgroundColor: "#ffffff",
                    cursor: disabled || !orgAllowed ? "not-allowed" : "pointer",
                    opacity: !orgAllowed ? 0.7 : 1,
                  }}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={disabled || !orgAllowed}
                    onChange={(e) => toggleGroup(grp, e.target.checked)}
                    style={{ marginTop: "3px" }}
                  />
                  <span>
                    <span style={{ display: "block", fontSize: "13px", fontWeight: 600 }}>
                      {grp.label}
                    </span>
                    <span className="mono" style={{ display: "block", fontSize: "12px", color: "#6b7280", marginTop: "2px" }}>
                      {grp.scopes.join(", ")} · {grp.token_type}
                    </span>
                    {!orgAllowed && (
                      <span style={{ display: "block", fontSize: "11px", color: "#b45309", marginTop: "2px" }}>
                        Disabled for Single-workspace install. Choose Org-wide app install to enable.
                      </span>
                    )}
                  </span>
                </label>
              );
            })}
          </div>
        </details>
      )}

      {catalog.length > 0 && (
        <details
          style={{
            border: "1px solid var(--border-default)",
            borderRadius: "8px",
            padding: "10px 12px",
            backgroundColor: "#ffffff",
          }}
        >
          <summary style={{ cursor: "pointer", fontSize: "12px", fontWeight: 600, color: "#374151" }}>
            Capability to Slack API scope reference ({catalog.length} capabilities)
          </summary>
          <div style={{ overflowX: "auto", marginTop: "10px" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Capability</th>
                  <th>Access</th>
                  <th>Slack methods</th>
                  <th>Scope needed</th>
                  <th>Token</th>
                  <th>Plan</th>
                </tr>
              </thead>
              <tbody>
                {catalog.map((row) => (
                  <tr key={row.capability}>
                    <td className="mono">{row.capability}</td>
                    <td>
                      <AccessBadge tier={row.tier} />
                    </td>
                    <td className="mono" style={{ fontSize: "12px" }}>
                      {row.methods.join(", ")}
                    </td>
                    <td className="mono" style={{ fontSize: "12px" }}>
                      {row.scopes.join(", ")}
                    </td>
                    <td style={{ fontSize: "12px" }}>{row.token_type}</td>
                    <td style={{ fontSize: "12px", color: "var(--text-secondary)" }}>
                      {row.plan}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </div>
  );
}
