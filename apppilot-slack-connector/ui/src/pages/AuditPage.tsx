import { useOutletContext } from "react-router-dom";
import { AuditSection } from "../components/AuditSection";
import type { ShellOutletContext } from "../components/Shell";

export function AuditPage() {
  const { activeTarget, refreshTick } = useOutletContext<ShellOutletContext>();
  return (
    <AuditSection
      target={activeTarget || undefined}
      refreshTick={refreshTick}
    />
  );
}
