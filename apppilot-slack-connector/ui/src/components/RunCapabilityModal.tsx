import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { X } from "lucide-react";
import {
  run,
  type Capability,
  type CapabilityInputSchema,
  type MeResponse,
  type RunResponse,
  type SlackApprovalsStatus,
} from "../api";
import { AccessBadge, KindBadge, RiskBadge, StatusBadge } from "./Badges";
import { ErrorBanner } from "./ErrorBanner";

type FormValues = Record<string, string | boolean>;

function buildInitialValues(cap: Capability): FormValues {
  const initial: FormValues = {};
  for (const [key, schema] of Object.entries(cap.inputs ?? {})) {
    initial[key] = schema.type === "boolean" ? false : "";
  }
  return initial;
}

function buildTypedInputs(
  cap: Capability,
  values: FormValues
): Record<string, string | boolean | number> {
  const out: Record<string, string | boolean | number> = {};
  for (const [key, schema] of Object.entries(cap.inputs ?? {})) {
    const raw = values[key];
    if (schema.type === "boolean") {
      if (typeof raw === "boolean") {
        out[key] = raw;
      }
    } else if (schema.type === "integer") {
      const text = String(raw ?? "").trim();
      if (text !== "") {
        out[key] = Number.parseInt(text, 10);
      }
    } else {
      const text = String(raw ?? "").trim();
      if (text !== "") {
        out[key] = text;
      }
    }
  }
  return out;
}

interface RunCapabilityModalProps {
  capability: Capability;
  target: string;
  me: MeResponse | null;
  slackApprovals?: SlackApprovalsStatus;
  onClose: () => void;
  onCompleted: () => void;
}

export function RunCapabilityModal({
  capability,
  target,
  me,
  slackApprovals,
  onClose,
  onCompleted,
}: RunCapabilityModalProps) {
  const [requester, setRequester] = useState(() => me?.name ?? "");
  const [formValues, setFormValues] = useState<FormValues>(() =>
    buildInitialValues(capability)
  );
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<unknown>(null);
  const [runResult, setRunResult] = useState<RunResponse | null>(null);
  const [confirmPlan, setConfirmPlan] = useState<{
    summary: string;
    inputs: Record<string, string | boolean | number>;
  } | null>(null);

  const requesterLocked = Boolean(me?.name);
  const isApprovalTier = capability.tier === "approval";
  const canRequestApproval = me?.can.request_approval_tier ?? true;
  const applyButtonDisabled = isApprovalTier && !canRequestApproval;
  const applyButtonLabel = isApprovalTier ? "Request approval" : "Apply";

  const validateRequired = (): string | null => {
    if (!requesterLocked && !requester.trim()) {
      return "Requester is required.";
    }
    for (const [key, schema] of Object.entries(capability.inputs ?? {})) {
      if (schema.required && schema.type !== "boolean") {
        const val = String(formValues[key] ?? "").trim();
        if (!val) {
          return `Input "${key}" is required.`;
        }
      }
    }
    return null;
  };

  const executeRun = async (
    inputs: Record<string, string | boolean | number>,
    apply: boolean
  ) => {
    setRunning(true);
    setRunError(null);
    try {
      const result = await run({
        capability: capability.name,
        inputs,
        apply,
        requester: requester.trim() || undefined,
        target,
      });
      setRunResult(result);
      onCompleted();
    } catch (err) {
      setRunError(err);
    } finally {
      setRunning(false);
    }
  };

  const handleDryRun = async (e: FormEvent) => {
    e.preventDefault();
    const err = validateRequired();
    if (err) {
      setRunError(new Error(err));
      return;
    }
    setConfirmPlan(null);
    await executeRun(buildTypedInputs(capability, formValues), false);
  };

  const handleApplyClick = async () => {
    if (applyButtonDisabled) return;
    const err = validateRequired();
    if (err) {
      setRunError(new Error(err));
      return;
    }

    const inputs = buildTypedInputs(capability, formValues);
    const needsConfirmation =
      capability.kind === "write" || capability.approval_required;

    if (!needsConfirmation) {
      await executeRun(inputs, true);
      return;
    }

    setRunning(true);
    setRunError(null);
    try {
      const preview = await run({
        capability: capability.name,
        inputs,
        apply: false,
        requester: requester.trim() || undefined,
        target,
      });
      setRunResult(preview);
      if (preview.status === "denied" || preview.status === "failed") {
        return;
      }
      const summary =
        preview.plan?.summary ||
        preview.message ||
        `Apply ${capability.name}`;
      setConfirmPlan({ summary, inputs });
    } catch (err2) {
      setRunError(err2);
    } finally {
      setRunning(false);
    }
  };

  const handleConfirmApply = async () => {
    if (!confirmPlan) return;
    const inputs = confirmPlan.inputs;
    setConfirmPlan(null);
    await executeRun(inputs, true);
  };

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        backgroundColor: "rgba(17, 24, 39, 0.45)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: "24px",
        zIndex: 50,
      }}
      onClick={onClose}
    >
      <div
        className="card"
        style={{
          width: "100%",
          maxWidth: "680px",
          maxHeight: "90vh",
          overflowY: "auto",
          padding: "24px",
        }}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="run-cap-title"
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            marginBottom: "8px",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
            <h2
              id="run-cap-title"
              className="font-mono-code"
              style={{
                margin: 0,
                fontSize: "16px",
                fontWeight: 600,
                color: "var(--text-primary)",
              }}
            >
              {capability.name}
            </h2>
            <KindBadge kind={capability.kind} />
            <AccessBadge tier={capability.tier} />
            <RiskBadge risk={capability.risk} />
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            style={{
              border: "none",
              background: "transparent",
              color: "var(--text-muted)",
              cursor: "pointer",
              padding: "4px",
            }}
          >
            <X size={18} />
          </button>
        </div>

        <p
          style={{
            margin: "0 0 16px 0",
            fontSize: "13px",
            color: "var(--text-muted)",
            lineHeight: 1.5,
          }}
        >
          {capability.description}
        </p>

        <form onSubmit={handleDryRun}>
          <div style={{ marginBottom: "14px" }}>
            <label
              htmlFor="run-requester"
              style={{
                display: "block",
                fontSize: "13px",
                fontWeight: 600,
                color: "var(--text-primary)",
                marginBottom: "4px",
              }}
            >
              Requester{" "}
              {!requesterLocked && <span style={{ color: "#dc2626" }}>*</span>}
            </label>
            <input
              id="run-requester"
              type="text"
              required={!requesterLocked}
              readOnly={requesterLocked}
              value={requester}
              onChange={(e) => setRequester(e.target.value)}
              placeholder="operator.name"
              style={{
                width: "100%",
                height: "36px",
                padding: "0 10px",
                borderRadius: "var(--radius-md)",
                border: "1px solid var(--border-strong)",
                backgroundColor: requesterLocked
                  ? "var(--bg-subtle)"
                  : "var(--bg-surface)",
                fontSize: "13px",
                color: "var(--text-primary)",
              }}
            />
          </div>

          {Object.entries(capability.inputs ?? {}).map(
            ([name, schema]: [string, CapabilityInputSchema]) => (
              <div key={name} style={{ marginBottom: "14px" }}>
                {schema.type === "boolean" ? (
                  <label
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "8px",
                      fontSize: "13px",
                      fontWeight: 600,
                      color: "var(--text-primary)",
                      cursor: "pointer",
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={Boolean(formValues[name])}
                      onChange={(e) =>
                        setFormValues((prev) => ({
                          ...prev,
                          [name]: e.target.checked,
                        }))
                      }
                    />
                    <span className="font-mono-code">{name}</span>
                    {schema.required && (
                      <span style={{ color: "#dc2626" }}>*</span>
                    )}
                  </label>
                ) : (
                  <>
                    <label
                      htmlFor={`input-${name}`}
                      style={{
                        display: "block",
                        fontSize: "13px",
                        fontWeight: 600,
                        color: "var(--text-primary)",
                        marginBottom: "4px",
                      }}
                    >
                      <span className="font-mono-code">{name}</span>{" "}
                      {schema.required && (
                        <span style={{ color: "#dc2626" }}>*</span>
                      )}
                    </label>
                    {schema.enum && schema.enum.length > 0 ? (
                      <select
                        id={`input-${name}`}
                        value={String(formValues[name] ?? "")}
                        required={Boolean(schema.required)}
                        onChange={(e) =>
                          setFormValues((prev) => ({
                            ...prev,
                            [name]: e.target.value,
                          }))
                        }
                        style={{
                          width: "100%",
                          height: "36px",
                          padding: "0 10px",
                          borderRadius: "var(--radius-md)",
                          border: "1px solid var(--border-strong)",
                          fontSize: "13px",
                          color: "var(--text-primary)",
                          backgroundColor: "var(--bg-surface)",
                        }}
                      >
                        <option value="">Select {name}</option>
                        {schema.enum.map((opt) => (
                          <option key={opt} value={opt}>
                            {opt}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        id={`input-${name}`}
                        type={schema.type === "integer" ? "number" : "text"}
                        step={schema.type === "integer" ? 1 : undefined}
                        maxLength={schema.maxLength}
                        required={Boolean(schema.required)}
                        value={String(formValues[name] ?? "")}
                        onChange={(e) =>
                          setFormValues((prev) => ({
                            ...prev,
                            [name]: e.target.value,
                          }))
                        }
                        style={{
                          width: "100%",
                          height: "36px",
                          padding: "0 10px",
                          borderRadius: "var(--radius-md)",
                          border: "1px solid var(--border-strong)",
                          fontSize: "13px",
                          color: "var(--text-primary)",
                        }}
                      />
                    )}
                  </>
                )}
                {schema.description && (
                  <div
                    style={{
                      fontSize: "12px",
                      color: "var(--text-muted)",
                      marginTop: "4px",
                    }}
                  >
                    {schema.description}
                  </div>
                )}
              </div>
            )
          )}

          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "8px",
              marginTop: "16px",
            }}
          >
            <button
              type="submit"
              className="btn-secondary"
              disabled={running}
            >
              {running ? "Running…" : "Dry run"}
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={running || applyButtonDisabled}
              title={
                applyButtonDisabled
                  ? "Approval-tier changes are requested by an operator and approved by the owner."
                  : undefined
              }
              onClick={handleApplyClick}
              style={
                capability.approval_required && !applyButtonDisabled
                  ? { backgroundColor: "#dc2626" }
                  : undefined
              }
            >
              {applyButtonLabel}
            </button>
          </div>
        </form>

        {confirmPlan && (
          <div
            role="alertdialog"
            aria-labelledby="confirm-apply-heading"
            style={{
              marginTop: "16px",
              padding: "14px",
              borderRadius: "var(--radius-md)",
              backgroundColor: "var(--badge-amber-bg)",
              border: "1px solid #fcd34d",
            }}
          >
            <div
              id="confirm-apply-heading"
              style={{
                fontSize: "14px",
                fontWeight: 600,
                color: "var(--badge-amber-text)",
                marginBottom: "4px",
              }}
            >
              {isApprovalTier ? "Confirm approval request" : "Confirm apply"}
            </div>
            <div
              style={{
                fontSize: "13px",
                color: "var(--badge-amber-text)",
                marginBottom: "10px",
              }}
            >
              {confirmPlan.summary}
            </div>
            <div style={{ display: "flex", gap: "8px" }}>
              <button
                type="button"
                className="btn-primary"
                disabled={running}
                onClick={handleConfirmApply}
                style={{ backgroundColor: "#d97706", height: "32px" }}
              >
                {isApprovalTier ? "Request approval" : "Confirm apply"}
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={running}
                onClick={() => setConfirmPlan(null)}
                style={{ height: "32px" }}
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {Boolean(runError) && (
          <div style={{ marginTop: "16px" }}>
            <ErrorBanner error={runError} />
          </div>
        )}

        {runResult && (
          <div
            style={{
              marginTop: "16px",
              padding: "14px",
              borderRadius: "var(--radius-md)",
              backgroundColor: "var(--bg-page)",
              border: "1px solid var(--border-default)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                marginBottom: "8px",
              }}
            >
              <StatusBadge status={runResult.status} />
              <span
                style={{
                  fontSize: "13px",
                  fontWeight: 500,
                  color: "var(--text-primary)",
                }}
              >
                {runResult.message}
              </span>
            </div>

            {runResult.status === "needs_approval" &&
              runResult.approval_request && (
                <div
                  style={{
                    marginTop: "8px",
                    padding: "10px 12px",
                    borderRadius: "var(--radius-sm)",
                    backgroundColor: "var(--badge-amber-bg)",
                    fontSize: "13px",
                    color: "var(--badge-amber-text)",
                  }}
                >
                  <strong>
                    {slackApprovals?.enabled
                      ? `Sent to ${
                          slackApprovals.owner_display_name ||
                          slackApprovals.owner_name ||
                          "the owner"
                        } in Slack and waiting for approval.`
                      : "Waiting for the owner to approve"}
                  </strong>{" "}
                  — request{" "}
                  <code className="font-mono-code">
                    {runResult.approval_request}
                  </code>{" "}
                  —{" "}
                  <Link
                    to="/approvals"
                    style={{
                      color: "var(--color-primary)",
                      fontWeight: 600,
                      textDecoration: "underline",
                    }}
                  >
                    Go to Approvals
                  </Link>
                </div>
              )}

            {runResult.plan && (
              <div style={{ marginTop: "10px" }}>
                {runResult.plan.summary && (
                  <div
                    style={{
                      fontSize: "13px",
                      color: "var(--text-primary)",
                      marginBottom: "8px",
                    }}
                  >
                    {runResult.plan.summary}
                  </div>
                )}
                {(runResult.plan.before !== undefined ||
                  runResult.plan.after !== undefined) && (
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "1fr 1fr",
                      gap: "10px",
                    }}
                  >
                    <div>
                      <div
                        style={{
                          fontSize: "11px",
                          fontWeight: 600,
                          color: "var(--text-muted)",
                          marginBottom: "4px",
                        }}
                      >
                        BEFORE
                      </div>
                      <pre
                        className="font-mono-code"
                        style={{
                          margin: 0,
                          padding: "8px",
                          borderRadius: "6px",
                          backgroundColor: "var(--bg-surface)",
                          border: "1px solid var(--border-default)",
                          fontSize: "12px",
                          overflowX: "auto",
                        }}
                      >
                        {JSON.stringify(runResult.plan.before, null, 2)}
                      </pre>
                    </div>
                    <div>
                      <div
                        style={{
                          fontSize: "11px",
                          fontWeight: 600,
                          color: "var(--text-muted)",
                          marginBottom: "4px",
                        }}
                      >
                        AFTER
                      </div>
                      <pre
                        className="font-mono-code"
                        style={{
                          margin: 0,
                          padding: "8px",
                          borderRadius: "6px",
                          backgroundColor: "var(--bg-surface)",
                          border: "1px solid var(--border-default)",
                          fontSize: "12px",
                          overflowX: "auto",
                        }}
                      >
                        {JSON.stringify(runResult.plan.after, null, 2)}
                      </pre>
                    </div>
                  </div>
                )}
              </div>
            )}

            {runResult.data !== undefined && (
              <div style={{ marginTop: "10px" }}>
                <div
                  style={{
                    fontSize: "11px",
                    fontWeight: 600,
                    color: "var(--text-muted)",
                    marginBottom: "4px",
                  }}
                >
                  DATA
                </div>
                <pre
                  className="font-mono-code"
                  style={{
                    margin: 0,
                    padding: "8px",
                    borderRadius: "6px",
                    backgroundColor: "var(--bg-surface)",
                    border: "1px solid var(--border-default)",
                    fontSize: "12px",
                    maxHeight: "240px",
                    overflow: "auto",
                  }}
                >
                  {JSON.stringify(runResult.data, null, 2)}
                </pre>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
