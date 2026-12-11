import { useOutletContext } from "react-router-dom";
import { OperationsSection } from "../components/OperationsSection";
import type { ShellOutletContext } from "../components/Shell";

export function OperationsPage() {
  const { activeTarget, refreshTick } = useOutletContext<ShellOutletContext>();
  return (
    <OperationsSection
      target={activeTarget || undefined}
      refreshTick={refreshTick}
    />
  );
}
