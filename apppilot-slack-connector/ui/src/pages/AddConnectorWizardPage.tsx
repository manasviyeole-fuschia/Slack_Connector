import { useCallback, useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import {
  slackState as fetchSlackStateApi,
  type SlackConnectorStateResponse,
  type SlackTestStep,
} from "../api";
import { ErrorBanner } from "../components/ErrorBanner";
import type { ShellOutletContext } from "../components/Shell";
import { SlackIcon } from "../components/SlackIcon";
import {
  ConnectorStepper,
  type StepDefinition,
} from "../components/connector/ConnectorStepper";
import { Step1Connect } from "../components/connector/Step1Connect";
import { Step2ConfigureAndReview } from "../components/connector/Step2ConfigureAndReview";
import { Step3LiveView } from "../components/connector/Step3LiveView";

type FlowStep = "step1" | "review" | "manual" | "live";

const ONE_CLICK_STEPS: StepDefinition[] = [
  { id: "step1", label: "Pick app and sign in" },
  { id: "review", label: "Review and activate" },
  { id: "live", label: "Live" },
];

const MANUAL_STEPS: StepDefinition[] = [
  { id: "step1", label: "Pick app and sign in" },
  { id: "manual", label: "Configure" },
  { id: "live", label: "Live" },
];

export function AddConnectorWizardPage() {
  const { activeTarget, meData, refreshTick, refreshAll } =
    useOutletContext<ShellOutletContext>();

  const [stateData, setStateData] =
    useState<SlackConnectorStateResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [flowStep, setFlowStep] = useState<FlowStep | null>(null);
  const [oneClickSteps, setOneClickSteps] = useState<SlackTestStep[] | null>(
    null
  );
  const [manualReloadTick, setManualReloadTick] = useState(0);

  const loadState = useCallback(() => {
    setManualReloadTick((n) => n + 1);
  }, []);

  useEffect(() => {
    let active = true;
    fetchSlackStateApi(activeTarget || undefined)
      .then((res) => {
        if (!active) return;
        setStateData(res);
        setError(null);
        setFlowStep((prev) => {
          if (prev === null && res.connection?.status === "active") {
            return "live";
          }
          return prev ?? "step1";
        });
      })
      .catch((e) => {
        if (!active) return;
        setError(e);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [activeTarget, refreshTick, manualReloadTick]);

  const effectiveTarget = stateData?.target || activeTarget;
  const activeStep: FlowStep = flowStep ?? "step1";

  const stepsDef =
    activeStep === "manual" ? MANUAL_STEPS : ONE_CLICK_STEPS;
  const stepIndex =
    activeStep === "step1" ? 0 : activeStep === "live" ? 2 : 1;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "18px" }}>
      {/* Header */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "12px",
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
          <SlackIcon size={40} />
          <div>
            <h1
              style={{
                margin: 0,
                fontSize: "22px",
                fontWeight: 700,
                color: "var(--text-primary)",
              }}
            >
              {activeStep === "live"
                ? `Slack connector (${effectiveTarget})`
                : "Add a connector to Slack"}
            </h1>
            <div style={{ marginTop: "3px", fontSize: "13px", color: "var(--text-secondary)" }}>
              Workspace target: <span className="mono">{effectiveTarget || "-"}</span>
            </div>
          </div>
        </div>
        <button
          type="button"
          className="btn-secondary"
          disabled={loading}
          onClick={loadState}
        >
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      <ConnectorStepper steps={stepsDef} currentIndex={stepIndex} />

      <ErrorBanner error={error} />

      {loading && !stateData && (
        <div className="ref-card" style={{ fontSize: "13px", color: "var(--text-muted)" }}>
          Loading Slack connector state...
        </div>
      )}

      {stateData && activeStep === "step1" && (
        <Step1Connect
          stateData={stateData}
          meData={meData}
          target={effectiveTarget}
          onOneClickTested={(steps) => {
            setOneClickSteps(steps);
            setFlowStep("review");
          }}
          onChooseManual={() => {
            setOneClickSteps(null);
            setFlowStep("manual");
          }}
          onViewReviewReadOnly={() => setFlowStep("review")}
          onRequestSubmitted={() => {
            loadState();
            refreshAll();
          }}
        />
      )}

      {stateData && (activeStep === "review" || activeStep === "manual") && (
        <Step2ConfigureAndReview
          mode={activeStep === "manual" ? "manual" : "review"}
          stateData={stateData}
          meData={meData}
          target={effectiveTarget}
          initialTestSteps={oneClickSteps}
          refreshTick={refreshTick}
          onBack={() => setFlowStep("step1")}
          onSaved={() => {
            loadState();
            refreshAll();
          }}
          onActivated={() => {
            setFlowStep("live");
            loadState();
            refreshAll();
          }}
        />
      )}

      {stateData && activeStep === "live" && (
        <Step3LiveView
          stateData={stateData}
          meData={meData}
          target={effectiveTarget}
          onChangePermissions={() => setFlowStep("manual")}
          onReconnect={() => setFlowStep("step1")}
          onDisconnected={() => {
            setFlowStep("step1");
            loadState();
            refreshAll();
          }}
        />
      )}
    </div>
  );
}
