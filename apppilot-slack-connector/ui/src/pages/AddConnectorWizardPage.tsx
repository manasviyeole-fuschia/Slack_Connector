import { Fragment, useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import {
  AlertTriangle,
  Check,
  Copy,
  Info,
  Play,
  X,
} from "lucide-react";
import {
  capabilities as fetchCapabilitiesApi,
  grants as fetchGrantsApi,
  overview as fetchOverviewApi,
  type OverviewResponse,
} from "../api";
import { StatusBadge } from "../components/Badges";
import { ErrorBanner } from "../components/ErrorBanner";
import type { ShellOutletContext } from "../components/Shell";

const STEPS = [
  "Instance",
  "Sign-in",
  "Grant",
  "Test",
  "Limits",
  "Activate",
] as const;

export function AddConnectorWizardPage() {
  const { targetsList } = useOutletContext<ShellOutletContext>();
  const [step, setStep] = useState(0);

  // Step 1: Instance
  const [instanceMode, setInstanceMode] = useState<"existing" | "new">(
    "existing"
  );
  const [selectedExisting, setSelectedExisting] = useState<string>("");
  const defaultExisting =
    targetsList.find((t) => t.active)?.name ?? targetsList[0]?.name ?? "";
  const existingTarget = selectedExisting || defaultExisting;
  const [newTargetName, setNewTargetName] = useState("");
  const [newTeamId, setNewTeamId] = useState("");

  // Step 2: Sign-in
  const [installMethod, setInstallMethod] = useState<"org" | "single">("org");

  // Step 3: Grant
  const [scopes, setScopes] = useState<string[]>([]);
  const [scopesErr, setScopesErr] = useState<unknown>(null);
  const [copiedScopes, setCopiedScopes] = useState(false);

  // Step 4 & 5: Test & Limits
  const [testOverview, setTestOverview] = useState<OverviewResponse | null>(
    null
  );
  const [testLoading, setTestLoading] = useState(false);
  const [testError, setTestError] = useState<unknown>(null);

  // Step 6: Activate
  const [copiedYaml, setCopiedYaml] = useState(false);

  const chosenName =
    instanceMode === "existing" ? existingTarget : newTargetName.trim();
  const chosenTeamId =
    instanceMode === "existing"
      ? targetsList.find((t) => t.name === existingTarget)?.team_id ||
        "T00000000"
      : newTeamId.trim();

  // Fetch scopes when entering Step 3
  useEffect(() => {
    if (step !== 2) return;
    let active = true;

    if (instanceMode === "existing" && existingTarget) {
      fetchGrantsApi(existingTarget)
        .then((res) => {
          if (!active) return;
          setScopes(res.required);
          setScopesErr(null);
        })
        .catch((err) => {
          if (active) setScopesErr(err);
        });
    } else {
      fetchCapabilitiesApi()
        .then((caps) => {
          if (!active) return;
          const unique = Array.from(
            new Set(
              caps.flatMap((c) =>
                (c.permissions ?? []).map((p) => p.split(/\s+/)[0])
              )
            )
          ).sort();
          setScopes(unique);
          setScopesErr(null);
        })
        .catch((err) => {
          if (active) setScopesErr(err);
        });
    }
    return () => {
      active = false;
    };
  }, [step, instanceMode, existingTarget]);

  // Auto-load overview for Limits step if existing target and not yet loaded
  useEffect(() => {
    if (step !== 4 || instanceMode !== "existing" || !existingTarget) return;
    if (testOverview && testOverview.target === existingTarget) return;
    let active = true;
    fetchOverviewApi(existingTarget)
      .then((res) => {
        if (active) setTestOverview(res);
      })
      .catch(() => {
        if (active) setTestOverview(null);
      });
    return () => {
      active = false;
    };
  }, [step, instanceMode, existingTarget, testOverview]);

  const runConnectionTest = async () => {
    if (instanceMode !== "existing" || !existingTarget) return;
    setTestLoading(true);
    setTestError(null);
    try {
      const res = await fetchOverviewApi(existingTarget);
      setTestOverview(res);
    } catch (err) {
      setTestOverview(null);
      setTestError(err);
    } finally {
      setTestLoading(false);
    }
  };

  const stepValid = (() => {
    if (step === 0) {
      if (instanceMode === "existing") return Boolean(existingTarget);
      return Boolean(newTargetName.trim()) && Boolean(newTeamId.trim());
    }
    return true;
  })();

  const yamlSnippet = `  ${chosenName || "slack-target"}:
    connector: connectors/slack
    settings:
      team_id: ${chosenTeamId || "T00000000"}
    auth:
      type: bearer
      token_secret: SLACK_USER_TOKEN
    scope:
      managed_groups:
      - apppilot-managed
      account_domains:
      - your-company.com`;

  const copyText = async (text: string, which: "scopes" | "yaml") => {
    try {
      await navigator.clipboard.writeText(text);
      if (which === "scopes") {
        setCopiedScopes(true);
        window.setTimeout(() => setCopiedScopes(false), 2000);
      } else {
        setCopiedYaml(true);
        window.setTimeout(() => setCopiedYaml(false), 2000);
      }
    } catch {
      // Ignore clipboard failure
    }
  };

  return (
    <div style={{ maxWidth: "820px" }}>
      {/* Stepper */}
      <nav
        aria-label="Add connector steps"
        style={{
          display: "flex",
          alignItems: "center",
          flexWrap: "wrap",
          gap: "10px",
          marginBottom: "24px",
        }}
      >
        {STEPS.map((label, idx) => {
          const isDone = idx < step;
          const isCurrent = idx === step;
          return (
            <Fragment key={label}>
              {idx > 0 && (
                <span style={{ color: "var(--text-faint)", fontSize: "14px" }}>
                  /
                </span>
              )}
              <div
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "8px",
                }}
              >
                <span
                  style={{
                    width: "24px",
                    height: "24px",
                    borderRadius: "9999px",
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                    fontSize: "12px",
                    fontWeight: 600,
                    backgroundColor:
                      isDone || isCurrent
                        ? "var(--color-primary)"
                        : "transparent",
                    color:
                      isDone || isCurrent ? "#ffffff" : "var(--text-muted)",
                    border:
                      isDone || isCurrent
                        ? "none"
                        : "1px solid var(--border-strong)",
                  }}
                >
                  {isDone ? <Check size={14} strokeWidth={2.5} /> : idx + 1}
                </span>
                <span
                  style={{
                    fontSize: "13px",
                    fontWeight: isCurrent ? 600 : 500,
                    color: isCurrent
                      ? "var(--text-primary)"
                      : "var(--text-muted)",
                  }}
                >
                  {label}
                </span>
              </div>
            </Fragment>
          );
        })}
      </nav>

      {/* STEP 1: Instance */}
      {step === 0 && (
        <div className="card" style={{ marginBottom: "18px" }}>
          <h2
            style={{
              margin: "0 0 14px 0",
              fontSize: "15px",
              fontWeight: 600,
            }}
          >
            Choose a Slack instance
          </h2>

          <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
            <label
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: "10px",
                cursor: "pointer",
              }}
            >
              <input
                type="radio"
                name="instanceMode"
                checked={instanceMode === "existing"}
                onChange={() => {
                  setInstanceMode("existing");
                  setTestOverview(null);
                  setTestError(null);
                }}
                style={{ marginTop: "3px" }}
              />
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: "13px", fontWeight: 600, marginBottom: "6px" }}>
                  Existing target
                </div>
                <select
                  aria-label="Existing target"
                  disabled={instanceMode !== "existing" || targetsList.length === 0}
                  value={existingTarget}
                  onChange={(e) => {
                    setSelectedExisting(e.target.value);
                    setTestOverview(null);
                    setTestError(null);
                  }}
                  className="font-mono-code"
                  style={{
                    width: "100%",
                    maxWidth: "340px",
                    height: "36px",
                    padding: "0 10px",
                    borderRadius: "var(--radius-md)",
                    border: "1px solid var(--border-strong)",
                    fontSize: "13px",
                    backgroundColor: "var(--bg-surface)",
                  }}
                >
                  {targetsList.map((t) => (
                    <option key={t.name} value={t.name}>
                      {`${t.name} (${t.backend}${t.team_id ? ` · ${t.team_id}` : ""})`}
                    </option>
                  ))}
                  {targetsList.length === 0 && (
                    <option value="">No targets available</option>
                  )}
                </select>
              </div>
            </label>

            <label
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: "10px",
                cursor: "pointer",
              }}
            >
              <input
                type="radio"
                name="instanceMode"
                checked={instanceMode === "new"}
                onChange={() => {
                  setInstanceMode("new");
                  setTestOverview(null);
                  setTestError(null);
                }}
                style={{ marginTop: "3px" }}
              />
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: "13px", fontWeight: 600, marginBottom: "8px" }}>
                  New target
                </div>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "1fr 1fr",
                    gap: "12px",
                  }}
                >
                  <div>
                    <label
                      htmlFor="wizard-target-name"
                      style={{
                        display: "block",
                        fontSize: "12px",
                        color: "var(--text-muted)",
                        marginBottom: "4px",
                      }}
                    >
                      Target name
                    </label>
                    <input
                      id="wizard-target-name"
                      type="text"
                      disabled={instanceMode !== "new"}
                      value={newTargetName}
                      onChange={(e) => setNewTargetName(e.target.value)}
                      placeholder="slack-team"
                      className="font-mono-code"
                      style={{
                        width: "100%",
                        height: "36px",
                        padding: "0 10px",
                        borderRadius: "var(--radius-md)",
                        border: "1px solid var(--border-strong)",
                        fontSize: "13px",
                      }}
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="wizard-team-id"
                      style={{
                        display: "block",
                        fontSize: "12px",
                        color: "var(--text-muted)",
                        marginBottom: "4px",
                      }}
                    >
                      Slack team ID
                    </label>
                    <input
                      id="wizard-team-id"
                      type="text"
                      disabled={instanceMode !== "new"}
                      value={newTeamId}
                      onChange={(e) => setNewTeamId(e.target.value)}
                      placeholder="T01234567"
                      className="font-mono-code"
                      style={{
                        width: "100%",
                        height: "36px",
                        padding: "0 10px",
                        borderRadius: "var(--radius-md)",
                        border: "1px solid var(--border-strong)",
                        fontSize: "13px",
                      }}
                    />
                  </div>
                </div>
              </div>
            </label>
          </div>
        </div>
      )}

      {/* STEP 2: Sign-in */}
      {step === 1 && (
        <div style={{ display: "flex", flexDirection: "column", gap: "16px", marginBottom: "18px" }}>
          <div className="card">
            <h2
              style={{
                margin: "0 0 4px 0",
                fontSize: "15px",
                fontWeight: 600,
              }}
            >
              {`How App Pilot signs in to ${chosenName}`}
            </h2>
            <div
              style={{
                fontSize: "12px",
                color: "var(--text-muted)",
                marginBottom: "14px",
              }}
            >
              Sign-in method
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
              <label
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  gap: "10px",
                  cursor: "pointer",
                }}
              >
                <input
                  type="radio"
                  name="installMethod"
                  checked={installMethod === "org"}
                  onChange={() => setInstallMethod("org")}
                  style={{ marginTop: "3px" }}
                />
                <div>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "8px",
                      marginBottom: "2px",
                    }}
                  >
                    <span style={{ fontSize: "13px", fontWeight: 600 }}>
                      Org-wide app install
                    </span>
                    <span className="badge badge-blue">Recommended</span>
                  </div>
                  <div style={{ fontSize: "13px", color: "var(--text-muted)" }}>
                    An Org Admin installs the app on the whole Enterprise Grid
                    org. Slack issues a bot token for messages and the
                    admin&apos;s user token for admin actions.
                  </div>
                </div>
              </label>

              <label
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  gap: "10px",
                  cursor: "pointer",
                }}
              >
                <input
                  type="radio"
                  name="installMethod"
                  checked={installMethod === "single"}
                  onChange={() => setInstallMethod("single")}
                  style={{ marginTop: "3px" }}
                />
                <div>
                  <div
                    style={{
                      fontSize: "13px",
                      fontWeight: 600,
                      marginBottom: "2px",
                    }}
                  >
                    Single-workspace install
                  </div>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "6px",
                      fontSize: "13px",
                      color: "var(--text-muted)",
                    }}
                  >
                    <AlertTriangle size={14} color="#d97706" style={{ flexShrink: 0 }} />
                    <span>
                      Covers one workspace only. Admin actions, such as
                      deactivating accounts, are not available.
                    </span>
                  </div>
                </div>
              </label>
            </div>
          </div>

          <div className="card">
            <h2
              style={{
                margin: "0 0 12px 0",
                fontSize: "15px",
                fontWeight: 600,
              }}
            >
              Where the credential is stored
            </h2>

            <div
              style={{
                display: "flex",
                flexDirection: "column",
                gap: "8px",
                marginBottom: "14px",
              }}
            >
              <label
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  fontSize: "13px",
                  fontWeight: 600,
                }}
              >
                <input type="radio" name="credStore" checked readOnly />
                <span>Environment variable (.env)</span>
              </label>

              <label
                title="Not in this POC"
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  fontSize: "13px",
                  color: "var(--text-faint)",
                  cursor: "not-allowed",
                }}
              >
                <input type="radio" name="credStore" disabled />
                <span>Your vault</span>
              </label>
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr 1fr",
                gap: "12px",
              }}
            >
              <div>
                <label
                  htmlFor="wizard-vault"
                  style={{
                    display: "block",
                    fontSize: "12px",
                    color: "var(--text-muted)",
                    marginBottom: "4px",
                  }}
                >
                  Vault
                </label>
                <input
                  id="wizard-vault"
                  type="text"
                  disabled
                  value="Environment (.env)"
                  style={{
                    width: "100%",
                    height: "36px",
                    padding: "0 10px",
                    borderRadius: "var(--radius-md)",
                    border: "1px solid var(--border-default)",
                    backgroundColor: "var(--bg-subtle)",
                    fontSize: "13px",
                    color: "var(--text-faint)",
                  }}
                />
              </div>
              <div>
                <label
                  htmlFor="wizard-path"
                  style={{
                    display: "block",
                    fontSize: "12px",
                    color: "var(--text-muted)",
                    marginBottom: "4px",
                  }}
                >
                  Path
                </label>
                <input
                  id="wizard-path"
                  type="text"
                  readOnly
                  value="SLACK_USER_TOKEN"
                  className="font-mono-code"
                  style={{
                    width: "100%",
                    height: "36px",
                    padding: "0 10px",
                    borderRadius: "var(--radius-md)",
                    border: "1px solid var(--border-default)",
                    backgroundColor: "var(--bg-page)",
                    fontSize: "13px",
                    color: "var(--text-secondary)",
                  }}
                />
              </div>
            </div>
          </div>

          <div
            style={{
              padding: "10px 14px",
              borderRadius: "var(--radius-md)",
              backgroundColor: "var(--color-primary-soft)",
              display: "flex",
              alignItems: "center",
              gap: "8px",
              fontSize: "13px",
              color: "var(--text-secondary)",
            }}
          >
            <Info size={15} color="var(--color-primary)" />
            <span>Secrets are write-only. App Pilot never shows them again.</span>
          </div>
        </div>
      )}

      {/* STEP 3: Grant */}
      {step === 2 && (
        <div className="card" style={{ marginBottom: "18px" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              marginBottom: "12px",
            }}
          >
            <h2 style={{ margin: 0, fontSize: "15px", fontWeight: 600 }}>
              Required Slack scopes
            </h2>
            <button
              type="button"
              className="btn-secondary"
              style={{ height: "30px", fontSize: "12px" }}
              onClick={() => copyText(scopes.join(", "), "scopes")}
              disabled={scopes.length === 0}
            >
              {copiedScopes ? <Check size={14} /> : <Copy size={14} />}
              <span>{copiedScopes ? "Copied" : "Copy"}</span>
            </button>
          </div>

          {Boolean(scopesErr) && <ErrorBanner error={scopesErr} />}

          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: "8px",
              marginBottom: "16px",
            }}
          >
            {scopes.map((s) => (
              <span key={s} className="badge badge-grey font-mono-code">
                {s}
              </span>
            ))}
          </div>

          <div style={{ fontSize: "13px", fontWeight: 600, marginBottom: "6px" }}>
            Install steps
          </div>
          <ol
            style={{
              margin: 0,
              paddingLeft: "18px",
              fontSize: "13px",
              color: "var(--text-secondary)",
              lineHeight: 1.6,
            }}
          >
            <li>Create a Slack app.</li>
            <li>Add these User Token Scopes.</li>
            <li>
              Have an owner or admin install it and copy the{" "}
              <code className="font-mono-code">xoxp-</code> token into{" "}
              <code className="font-mono-code">.env</code>.
            </li>
          </ol>
        </div>
      )}

      {/* STEP 4: Test */}
      {step === 3 && (
        <div className="card" style={{ marginBottom: "18px" }}>
          <h2
            style={{
              margin: "0 0 12px 0",
              fontSize: "15px",
              fontWeight: 600,
            }}
          >
            Test connector
          </h2>

          {instanceMode === "new" ? (
            <div
              style={{
                padding: "12px 14px",
                borderRadius: "var(--radius-md)",
                backgroundColor: "var(--bg-page)",
                border: "1px solid var(--border-default)",
                fontSize: "13px",
                color: "var(--text-secondary)",
              }}
            >
              Add the target to{" "}
              <code className="font-mono-code">targets.yaml</code> and restart
              the API to test it.
            </div>
          ) : (
            <>
              <div style={{ marginBottom: "14px" }}>
                <button
                  type="button"
                  className="btn-primary"
                  onClick={runConnectionTest}
                  disabled={testLoading}
                >
                  <Play size={14} />
                  <span>{testLoading ? "Testing…" : "Run test"}</span>
                </button>
              </div>

              {Boolean(testError) && <ErrorBanner error={testError} />}

              {testOverview && (
                <div
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    gap: "8px",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      padding: "10px 12px",
                      borderRadius: "var(--radius-md)",
                      border: "1px solid var(--border-default)",
                      fontSize: "13px",
                    }}
                  >
                    <span style={{ fontWeight: 600 }}>Connection</span>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
                      <StatusBadge status={testOverview.health.status} />
                      {testOverview.health.status === "Healthy" ? (
                        <Check size={15} color="#16a34a" />
                      ) : (
                        <X size={15} color="#dc2626" />
                      )}
                    </span>
                  </div>

                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      padding: "10px 12px",
                      borderRadius: "var(--radius-md)",
                      border: "1px solid var(--border-default)",
                      fontSize: "13px",
                    }}
                  >
                    <span style={{ fontWeight: 600 }}>Scopes</span>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
                      <span>
                        {`${testOverview.grants.granted_count ?? 0} of ${testOverview.grants.required_count}`}
                      </span>
                      {testOverview.grants.granted_count ===
                      testOverview.grants.required_count ? (
                        <Check size={15} color="#16a34a" />
                      ) : (
                        <X size={15} color="#dc2626" />
                      )}
                    </span>
                  </div>

                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      padding: "10px 12px",
                      borderRadius: "var(--radius-md)",
                      border: "1px solid var(--border-default)",
                      fontSize: "13px",
                    }}
                  >
                    <span style={{ fontWeight: 600 }}>Writes</span>
                    <span>
                      {testOverview.paused ? "Paused (kill switch on)" : "Ready"}
                    </span>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* STEP 5: Limits */}
      {step === 4 && (
        <div className="card" style={{ marginBottom: "18px" }}>
          <h2
            style={{
              margin: "0 0 12px 0",
              fontSize: "15px",
              fontWeight: 600,
            }}
          >
            Limits
          </h2>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "200px 1fr",
              gap: "10px 16px",
              fontSize: "13px",
              marginBottom: "14px",
            }}
          >
            <div style={{ color: "var(--text-muted)" }}>
              Max writes per hour
            </div>
            <div style={{ fontWeight: 600 }}>
              {instanceMode === "existing" && testOverview
                ? testOverview.rate_budget.max_writes_per_hour
                : "-"}
            </div>
            <div style={{ color: "var(--text-muted)" }}>Ceiling</div>
            <div style={{ fontWeight: 600 }}>
              {instanceMode === "existing" && testOverview
                ? testOverview.effective_permission.ceiling
                : "Read only (global dry_run_only default)"}
            </div>
          </div>
          <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>
            Change limits in{" "}
            <code className="font-mono-code">targets.yaml</code>.
          </div>
        </div>
      )}

      {/* STEP 6: Activate */}
      {step === 5 && (
        <div className="card" style={{ marginBottom: "18px" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              marginBottom: "10px",
            }}
          >
            <h2 style={{ margin: 0, fontSize: "15px", fontWeight: 600 }}>
              Activate target configuration
            </h2>
            <button
              type="button"
              className="btn-secondary"
              style={{ height: "30px", fontSize: "12px" }}
              onClick={() => copyText(yamlSnippet, "yaml")}
            >
              {copiedYaml ? <Check size={14} /> : <Copy size={14} />}
              <span>{copiedYaml ? "Copied" : "Copy"}</span>
            </button>
          </div>

          <p
            style={{
              margin: "0 0 12px 0",
              fontSize: "13px",
              color: "var(--text-secondary)",
            }}
          >
            Paste this under <code className="font-mono-code">targets:</code> in{" "}
            <code className="font-mono-code">targets.yaml</code>, then restart
            the API.
          </p>

          <pre
            className="font-mono-code"
            style={{
              margin: 0,
              padding: "14px",
              borderRadius: "var(--radius-md)",
              backgroundColor: "var(--bg-page)",
              border: "1px solid var(--border-default)",
              fontSize: "12px",
              overflowX: "auto",
            }}
          >
            {yamlSnippet}
          </pre>
        </div>
      )}

      {/* Navigation buttons */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
        }}
      >
        <button
          type="button"
          className="btn-secondary"
          disabled={step === 0}
          onClick={() => setStep((s) => Math.max(0, s - 1))}
        >
          Back
        </button>

        {step < STEPS.length - 1 ? (
          <button
            type="button"
            className="btn-primary"
            disabled={!stepValid}
            onClick={() =>
              setStep((s) => Math.min(STEPS.length - 1, s + 1))
            }
          >
            Continue
          </button>
        ) : (
          <Link to="/connectors" className="btn-primary">
            Done
          </Link>
        )}
      </div>
    </div>
  );
}
