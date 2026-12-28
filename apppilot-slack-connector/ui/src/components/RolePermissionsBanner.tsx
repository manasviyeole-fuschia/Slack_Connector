import type { MeResponse } from "../api";

export function RolePermissionsBanner({ me }: { me: MeResponse | null }) {
  if (!me) return null;

  const { can } = me;
  const sentences: string[] = [];

  if (can.run_read && can.run_operator_tier) {
    sentences.push("You can run read and operator-level actions.");
  } else if (can.run_read) {
    sentences.push("You can run read actions.");
  } else if (can.run_operator_tier) {
    sentences.push("You can run operator-level actions.");
  }

  if (can.request_approval_tier) {
    sentences.push("You can request approval for high-risk actions.");
  }

  if (can.approve) {
    sentences.push("You can approve requests from others.");
  }

  if (can.pause && can.resume) {
    sentences.push("You can pause and resume writes.");
  } else if (can.pause) {
    sentences.push("You can pause writes.");
  }

  const label = me.display_name || me.email || me.name || "Signed-in user";
  const rolesLabel =
    me.roles && me.roles.length > 0 ? me.roles.join(", ") : "no roles";

  return (
    <div
      style={{
        padding: "12px 16px",
        marginBottom: "16px",
        borderRadius: "var(--radius-card)",
        backgroundColor: "var(--bg-subtle)",
        border: "1px solid var(--border-default)",
        fontSize: "13px",
        color: "var(--text-secondary)",
        lineHeight: 1.5,
      }}
    >
      <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
        {`Signed in as ${label} (${rolesLabel}).`}
      </span>{" "}
      {sentences.join(" ")}
    </div>
  );
}
