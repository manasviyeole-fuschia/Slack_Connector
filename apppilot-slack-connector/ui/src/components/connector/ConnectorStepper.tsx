import { Fragment } from "react";
import { Check } from "lucide-react";

export interface StepDefinition {
  id: string;
  label: string;
}

interface ConnectorStepperProps {
  steps: StepDefinition[];
  currentIndex: number;
}

export function ConnectorStepper({ steps, currentIndex }: ConnectorStepperProps) {
  return (
    <nav aria-label="Setup steps" className="ref-stepper">
      {steps.map((step, idx) => {
        const isDone = idx < currentIndex;
        const isActive = idx === currentIndex;
        return (
          <Fragment key={step.id}>
            {idx > 0 && (
              <span aria-hidden="true" className="ref-step-sep">
                /
              </span>
            )}
            <div
              className={`ref-step-item ${
                isDone ? "is-done" : isActive ? "is-active" : ""
              }`}
              aria-current={isActive ? "step" : undefined}
            >
              <span className="ref-step-num">
                {isDone ? <Check size={13} /> : idx + 1}
              </span>
              <span>{step.label}</span>
            </div>
          </Fragment>
        );
      })}
    </nav>
  );
}
