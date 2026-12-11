import { CircleAlert } from "lucide-react";
import { ApiError } from "../api";

export function ErrorBanner({ error }: { error: unknown }) {
  if (!error) return null;

  const message =
    error instanceof Error
      ? error.message
      : "An unexpected error occurred communicating with the API.";
  const code = error instanceof ApiError ? error.code : undefined;

  return (
    <div
      role="alert"
      style={{
        backgroundColor: "var(--bg-pause)",
        border: "1px solid var(--border-pause)",
        borderRadius: "var(--radius-card)",
        padding: "14px 16px",
        marginBottom: "16px",
        display: "flex",
        alignItems: "flex-start",
        gap: "10px",
        color: "var(--badge-red-text)",
      }}
    >
      <CircleAlert
        size={18}
        color="#dc2626"
        style={{ flexShrink: 0, marginTop: "2px" }}
      />
      <div style={{ fontSize: "13px", lineHeight: 1.45 }}>
        <div style={{ fontWeight: 600 }}>{message}</div>
        {code && (
          <div
            className="font-mono-code"
            style={{ fontSize: "12px", marginTop: "3px" }}
          >
            code: {code}
          </div>
        )}
      </div>
    </div>
  );
}
