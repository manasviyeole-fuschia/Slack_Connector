import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { capabilities as fetchCapabilitiesApi, type Capability } from "../api";
import {
  ACCESS_HEADER_TOOLTIP,
  AccessBadge,
  HeaderWithTooltip,
  KindBadge,
  RISK_HEADER_TOOLTIP,
  RiskBadge,
} from "../components/Badges";
import { ErrorBanner } from "../components/ErrorBanner";
import { RolePermissionsBanner } from "../components/RolePermissionsBanner";
import { RunCapabilityModal } from "../components/RunCapabilityModal";
import type { ShellOutletContext } from "../components/Shell";

export function CapabilitiesPage() {
  const { activeTarget, overviewData, meData, refreshTick, refreshAll } =
    useOutletContext<ShellOutletContext>();
  const [caps, setCaps] = useState<Capability[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [selectedCap, setSelectedCap] = useState<Capability | null>(null);

  useEffect(() => {
    let active = true;
    fetchCapabilitiesApi(activeTarget || undefined)
      .then((items) => {
        if (!active) return;
        setCaps(items);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setCaps([]);
        setError(err);
      });
    return () => {
      active = false;
    };
  }, [activeTarget, refreshTick]);

  return (
    <div>
      <h1
        style={{
          margin: "0 0 18px 0",
          fontSize: "22px",
          fontWeight: 700,
          color: "var(--text-primary)",
        }}
      >
        Capabilities
      </h1>

      <RolePermissionsBanner me={meData} />

      {Boolean(error) && <ErrorBanner error={error} />}

      {!error && (
        <div className="card" style={{ padding: 0, overflow: "hidden" }}>
          <div style={{ overflowX: "auto" }}>
            <table className="data-table" style={{ tableLayout: "fixed" }}>
              <colgroup>
                <col style={{ width: "21%" }} />
                <col style={{ width: "8%" }} />
                <col style={{ width: "14%" }} />
                <col style={{ width: "10%" }} />
                <col style={{ width: "9%" }} />
                <col style={{ width: "30%" }} />
                <col style={{ width: "8%" }} />
              </colgroup>
              <thead>
                <tr>
                  <th>Capability</th>
                  <th>Kind</th>
                  <th>
                    <HeaderWithTooltip
                      label="Access"
                      tooltip={ACCESS_HEADER_TOOLTIP}
                    />
                  </th>
                  <th>
                    <HeaderWithTooltip
                      label="Risk"
                      tooltip={RISK_HEADER_TOOLTIP}
                    />
                  </th>
                  <th>Reversible</th>
                  <th>Description</th>
                  <th style={{ textAlign: "right" }}>Action</th>
                </tr>
              </thead>
              <tbody>
                {caps.map((cap) => (
                  <tr key={cap.name}>
                    <td
                      className="font-mono-code"
                      style={{
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {cap.name}
                    </td>
                    <td>
                      <KindBadge kind={cap.kind} />
                    </td>
                    <td>
                      <AccessBadge tier={cap.tier} />
                    </td>
                    <td>
                      <RiskBadge risk={cap.risk} />
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      {cap.reversible ? "Yes" : "No"}
                    </td>
                    <td
                      title={cap.description}
                      style={{
                        color: "var(--text-muted)",
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {cap.description}
                    </td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        type="button"
                        className="btn-secondary"
                        style={{ height: "30px", padding: "0 10px", fontSize: "12px" }}
                        onClick={() => setSelectedCap(cap)}
                      >
                        Run
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {selectedCap && (
        <RunCapabilityModal
          capability={selectedCap}
          target={activeTarget}
          me={meData}
          slackApprovals={overviewData?.slack_approvals}
          onClose={() => setSelectedCap(null)}
          onCompleted={refreshAll}
        />
      )}
    </div>
  );
}
