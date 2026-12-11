import { Fragment, useCallback, useEffect, useState } from "react";
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
  BookOpen,
  Bot,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  Columns3,
  FolderKanban,
  Gauge,
  GitBranch,
  HelpCircle,
  Layers,
  LayoutGrid,
  List,
  Lock,
  LogOut,
  PanelLeft,
  Search,
  Server,
  Shield,
  Sparkles,
  Users,
  Workflow,
} from "lucide-react";
import {
  getActiveTarget,
  getHostFromUrl,
  overview,
  setActiveTarget,
  targets,
  type MeResponse,
  type OverviewResponse,
  type TargetSummary,
} from "../api";
import { BRANDING } from "../branding";
import { useAuth } from "./authStore";

export interface ShellOutletContext {
  activeTarget: string;
  targetsList: TargetSummary[];
  overviewData: OverviewResponse | null;
  overviewError: unknown;
  meData: MeResponse | null;
  refreshTick: number;
  refreshAll: () => void;
}

const DISABLED_TOOLTIP = "Not part of this POC";

const KANBAN_CHILDREN = [
  { label: "AuthN/Z", icon: Lock },
  { label: "Federation", icon: GitBranch },
  { label: "Directories", icon: Users },
  { label: "Governance", icon: Shield },
  { label: "NHI/Agents", icon: Bot },
  { label: "Security", icon: Shield },
  { label: "Helpdesk", icon: HelpCircle },
];

function getInitials(name: string): string {
  const parts = name.trim().split(/[\s._-]+/).filter(Boolean);
  if (parts.length === 0) return "U";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

function formatRoleLabel(role: MeResponse["role"] | undefined): string {
  if (role === "owner") return "Owner";
  if (role === "operator") return "Operator";
  return "Open";
}

export function Shell() {
  const { target: routeTarget } = useParams<{ target?: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { meData, signOut } = useAuth();

  const urlTarget = routeTarget || searchParams.get("target") || "";
  const [selectedTarget, setSelectedTarget] = useState<string>(() => {
    const initial = urlTarget || getActiveTarget();
    if (initial) setActiveTarget(initial);
    return initial;
  });
  const activeTargetState = urlTarget || selectedTarget;

  const [targetsList, setTargetsList] = useState<TargetSummary[]>([]);
  const [overviewData, setOverviewData] = useState<OverviewResponse | null>(
    null
  );
  const [overviewError, setOverviewError] = useState<unknown>(null);
  const [kanbanOpen, setKanbanOpen] = useState(true);
  const [refreshTick, setRefreshTick] = useState(0);

  const refreshAll = useCallback(() => {
    setRefreshTick((n) => n + 1);
  }, []);

  useEffect(() => {
    if (activeTargetState) {
      setActiveTarget(activeTargetState);
    }
  }, [activeTargetState]);

  useEffect(() => {
    let active = true;
    targets(activeTargetState || undefined)
      .then((tList) => {
        if (!active) return;
        setTargetsList(tList);

        if (!activeTargetState) {
          const def = tList.find((t) => t.active)?.name ?? tList[0]?.name ?? "";
          if (def) {
            setActiveTarget(def);
            setSelectedTarget(def);
            if (!routeTarget) {
              const next = new URLSearchParams(searchParams);
              next.set("target", def);
              setSearchParams(next, { replace: true });
            }
          }
        }
      })
      .catch(() => {
        if (!active) return;
      });
    return () => {
      active = false;
    };
  }, [activeTargetState, refreshTick, routeTarget, searchParams, setSearchParams]);

  useEffect(() => {
    let active = true;
    overview(activeTargetState || undefined)
      .then((res) => {
        if (!active) return;
        setOverviewData(res);
        setOverviewError(null);
      })
      .catch((err) => {
        if (!active) return;
        setOverviewData(null);
        setOverviewError(err);
      });
    return () => {
      active = false;
    };
  }, [activeTargetState, refreshTick]);

  const effectiveTarget =
    activeTargetState ||
    overviewData?.target ||
    targetsList.find((t) => t.active)?.name ||
    targetsList[0]?.name ||
    "";

  const handleTargetChange = (nextTarget: string) => {
    setActiveTarget(nextTarget);
    setSelectedTarget(nextTarget);
    if (location.pathname.startsWith("/connectors/slack/")) {
      const segments = location.pathname.split("/");
      const tabPart = segments[4] ? `/${segments[4]}` : "";
      navigate(`/connectors/slack/${encodeURIComponent(nextTarget)}${tabPart}`);
    } else {
      const next = new URLSearchParams(searchParams);
      next.set("target", nextTarget);
      setSearchParams(next);
    }
  };

  const handleSignOut = () => {
    signOut();
    navigate("/login", { replace: true });
  };

  const workspaceName =
    overviewData?.workspace.name || effectiveTarget || "Slack";
  const workspaceDomain =
    getHostFromUrl(overviewData?.workspace.url) ||
    overviewData?.workspace.team_id ||
    targetsList.find((t) => t.name === effectiveTarget)?.team_id ||
    "";

  const backend = overviewData?.backend;
  const isLive = backend === "live";
  const isSimulated = backend === "simulated";
  const footerDotColor = isLive
    ? "#d97706"
    : isSimulated
      ? "#16a34a"
      : "#dc2626";
  const footerLabel = isLive
    ? "LIVE SLACK"
    : isSimulated
      ? "simulated"
      : overviewError
        ? "unreachable"
        : "connecting…";

  const breadcrumbs: { label: string; to?: string }[] = [
    { label: "Home", to: "/" },
  ];
  if (location.pathname === "/") {
    breadcrumbs.push({ label: "Dashboard" });
  } else if (location.pathname === "/connectors") {
    breadcrumbs.push({ label: "Connectors" }, { label: "Slack" });
  } else if (location.pathname === "/connectors/new") {
    breadcrumbs.push(
      { label: "Connectors", to: "/connectors" },
      { label: "Slack", to: "/connectors" },
      { label: "Add a connector" }
    );
  } else if (location.pathname.startsWith("/connectors/slack/")) {
    breadcrumbs.push(
      { label: "Connectors", to: "/connectors" },
      { label: "Slack", to: "/connectors" },
      { label: overviewData?.title || `Slack - ${effectiveTarget}` }
    );
  } else if (location.pathname === "/approvals") {
    breadcrumbs.push({ label: "Approvals" });
  } else if (location.pathname === "/operations") {
    breadcrumbs.push({ label: "Operations" });
  } else if (location.pathname === "/audit") {
    breadcrumbs.push({ label: "Audit" });
  }

  const userName = meData?.display_name || meData?.name || "Local user";
  const roleLabel = formatRoleLabel(meData?.role);
  const roleBadgeClass =
    meData?.role === "owner" ? "badge badge-blue" : "badge badge-grey";
  const pendingCount = overviewData?.pending_approvals ?? 0;

  return (
    <div className="shell-root">
      <aside className="shell-sidebar">
        <div>
          {/* Workspace Header */}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "8px",
              padding: "12px 12px 10px 12px",
              borderBottom: "1px solid var(--border-default)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                minWidth: 0,
              }}
            >
              <div
                style={{
                  width: "30px",
                  height: "30px",
                  minWidth: "30px",
                  borderRadius: "7px",
                  backgroundColor: "var(--color-primary)",
                  color: "#ffffff",
                  fontSize: "13px",
                  fontWeight: 700,
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                }}
              >
                {workspaceName.slice(0, 1).toUpperCase()}
              </div>
              <div className="sidebar-hide-sm" style={{ minWidth: 0 }}>
                <div
                  style={{
                    fontSize: "13px",
                    fontWeight: 600,
                    color: "var(--text-primary)",
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {workspaceName}
                </div>
                {workspaceDomain && (
                  <div
                    style={{
                      fontSize: "11px",
                      color: "var(--text-muted)",
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {workspaceDomain}
                  </div>
                )}
              </div>
            </div>
            <PanelLeft
              size={15}
              color="var(--text-faint)"
              className="sidebar-hide-sm"
            />
          </div>

          {/* HOME */}
          <div className="sidebar-section-label sidebar-hide-sm">HOME</div>
          <NavLink
            to="/"
            end
            title="Dashboard"
            className={({ isActive }) =>
              `sidebar-item${isActive ? " sidebar-item-active" : ""}`
            }
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <Gauge size={15} />
              <span className="sidebar-hide-sm">Dashboard</span>
            </span>
          </NavLink>
          <NavLink
            to="/connectors"
            end
            title="Connectors"
            className={({ isActive }) =>
              `sidebar-item${
                isActive || location.pathname.startsWith("/connectors")
                  ? " sidebar-item-active"
                  : ""
              }`
            }
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <Layers size={15} />
              <span className="sidebar-hide-sm">Connectors</span>
            </span>
          </NavLink>
          <button
            type="button"
            disabled
            title={DISABLED_TOOLTIP}
            className="sidebar-item sidebar-item-disabled"
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <Search size={15} />
              <span className="sidebar-hide-sm">Search</span>
            </span>
          </button>

          {/* WORKBENCH */}
          <div className="sidebar-section-label sidebar-hide-sm">WORKBENCH</div>
          <button
            type="button"
            onClick={() => setKanbanOpen((v) => !v)}
            className="sidebar-item"
            aria-expanded={kanbanOpen}
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <Columns3 size={15} />
              <span className="sidebar-hide-sm">Kanban</span>
            </span>
            {kanbanOpen ? (
              <ChevronDown size={14} className="sidebar-hide-sm" />
            ) : (
              <ChevronRight size={14} className="sidebar-hide-sm" />
            )}
          </button>

          {kanbanOpen &&
            KANBAN_CHILDREN.map(({ label, icon: Icon }) => (
              <button
                key={label}
                type="button"
                disabled
                title={DISABLED_TOOLTIP}
                className="sidebar-item sidebar-item-child sidebar-item-disabled"
              >
                <span
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "8px",
                  }}
                >
                  <Icon size={14} />
                  <span className="sidebar-hide-sm">{label}</span>
                </span>
              </button>
            ))}

          <NavLink
            to="/approvals"
            title="Needs Human Attention"
            className={({ isActive }) =>
              `sidebar-item${isActive ? " sidebar-item-active" : ""}`
            }
          >
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "8px",
                minWidth: 0,
              }}
            >
              <CircleCheck size={15} style={{ flexShrink: 0 }} />
              <span
                className="sidebar-hide-sm"
                style={{
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                Needs Human Attention
              </span>
            </span>
            {pendingCount > 0 && (
              <span className="badge badge-amber sidebar-hide-sm">
                {pendingCount}
              </span>
            )}
          </NavLink>

          <NavLink
            to={
              effectiveTarget
                ? `/connectors/slack/${encodeURIComponent(effectiveTarget)}/activity`
                : "/operations"
            }
            title="All"
            className={({ isActive }) =>
              `sidebar-item${
                isActive ||
                location.pathname.endsWith("/activity") ||
                location.pathname === "/operations" ||
                location.pathname === "/audit"
                  ? " sidebar-item-active"
                  : ""
              }`
            }
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <List size={15} />
              <span className="sidebar-hide-sm">All</span>
            </span>
          </NavLink>

          {/* AGENTS */}
          <div className="sidebar-section-label sidebar-hide-sm">AGENTS</div>
          <button
            type="button"
            disabled
            title={DISABLED_TOOLTIP}
            className="sidebar-item sidebar-item-disabled"
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <Bot size={15} />
              <span className="sidebar-hide-sm">{`${BRANDING.name} Agents`}</span>
            </span>
          </button>
          <button
            type="button"
            disabled
            title={DISABLED_TOOLTIP}
            className="sidebar-item sidebar-item-disabled"
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <Sparkles size={15} />
              <span className="sidebar-hide-sm">Agent Builder</span>
            </span>
          </button>
          <button
            type="button"
            disabled
            title={DISABLED_TOOLTIP}
            className="sidebar-item sidebar-item-disabled"
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <Workflow size={15} />
              <span className="sidebar-hide-sm">Workflows</span>
            </span>
          </button>

          {/* PROJECTS */}
          <div className="sidebar-section-label sidebar-hide-sm">PROJECTS</div>
          <button
            type="button"
            disabled
            title={DISABLED_TOOLTIP}
            className="sidebar-item sidebar-item-disabled"
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <FolderKanban size={15} />
              <span className="sidebar-hide-sm">All Projects</span>
            </span>
          </button>

          {/* KNOWLEDGE */}
          <div className="sidebar-section-label sidebar-hide-sm">KNOWLEDGE</div>
          <button
            type="button"
            disabled
            title={DISABLED_TOOLTIP}
            className="sidebar-item sidebar-item-disabled"
          >
            <span
              style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}
            >
              <BookOpen size={15} />
              <span className="sidebar-hide-sm">Institutional Knowledge</span>
            </span>
          </button>
        </div>

        {/* Bottom Footer + User Chip */}
        <div>
          <div
            style={{
              borderTop: "1px solid var(--border-default)",
              padding: "8px 12px",
              display: "flex",
              alignItems: "center",
              gap: "8px",
              fontSize: "12px",
            }}
            title={`Backend: ${footerLabel}`}
          >
            <span
              style={{
                width: "8px",
                height: "8px",
                minWidth: "8px",
                borderRadius: "9999px",
                backgroundColor: footerDotColor,
              }}
              aria-hidden="true"
            />
            <span
              className="sidebar-hide-sm"
              style={{
                color: isLive
                  ? "#b45309"
                  : isSimulated
                    ? "#166534"
                    : overviewError
                      ? "#b91c1c"
                      : "var(--text-muted)",
                fontWeight: isLive ? 700 : 500,
              }}
            >
              {footerLabel}
            </span>
          </div>

          <div
            style={{
              borderTop: "1px solid var(--border-default)",
              padding: "10px 12px",
              display: "flex",
              alignItems: "center",
              gap: "8px",
            }}
          >
            <div
              style={{
                width: "28px",
                height: "28px",
                minWidth: "28px",
                borderRadius: "9999px",
                backgroundColor: "var(--bg-subtle)",
                border: "1px solid var(--border-default)",
                color: "var(--text-secondary)",
                fontSize: "11px",
                fontWeight: 600,
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              {getInitials(userName)}
            </div>
            <div className="sidebar-hide-sm" style={{ minWidth: 0 }}>
              <div
                style={{
                  fontSize: "12px",
                  fontWeight: 600,
                  color: "var(--text-primary)",
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                {userName}
              </div>
              <div
                style={{
                  fontSize: "11px",
                  color: "var(--text-muted)",
                }}
              >
                {roleLabel}
              </div>
            </div>
          </div>
        </div>
      </aside>

      <div className="shell-main-col">
        <header className="shell-topbar">
          <nav
            aria-label="Breadcrumb"
            style={{
              display: "flex",
              alignItems: "center",
              gap: "6px",
              fontSize: "13px",
              color: "var(--text-muted)",
              minWidth: 0,
              overflow: "hidden",
              whiteSpace: "nowrap",
            }}
          >
            {breadcrumbs.map((crumb, idx) => (
              <Fragment key={`${crumb.label}-${idx}`}>
                {idx > 0 && (
                  <ChevronRight size={14} color="var(--text-faint)" />
                )}
                {crumb.to ? (
                  <Link
                    to={crumb.to}
                    style={{
                      color: "var(--text-muted)",
                      textDecoration: "none",
                    }}
                  >
                    {crumb.label}
                  </Link>
                ) : (
                  <span
                    style={{
                      color: "var(--text-primary)",
                      fontWeight: 500,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {crumb.label}
                  </span>
                )}
              </Fragment>
            ))}
          </nav>

          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "10px",
              flexShrink: 0,
            }}
          >
            {targetsList.length > 0 && (
              <div
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "6px",
                }}
              >
                <Server size={14} color="var(--text-muted)" />
                <select
                  aria-label="Active target"
                  value={effectiveTarget}
                  onChange={(e) => handleTargetChange(e.target.value)}
                  className="font-mono-code"
                  style={{
                    height: "32px",
                    padding: "0 10px",
                    borderRadius: "var(--radius-md)",
                    border: "1px solid var(--border-default)",
                    backgroundColor: "var(--bg-surface)",
                    fontSize: "12px",
                    color: "var(--text-primary)",
                    cursor: "pointer",
                  }}
                >
                  {targetsList.map((t) => (
                    <option key={t.name} value={t.name}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {/* User Chip */}
            <div
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "8px",
                padding: "3px 8px 3px 4px",
                borderRadius: "9999px",
                border: "1px solid var(--border-default)",
                backgroundColor: "var(--bg-page)",
              }}
            >
              <span
                style={{
                  width: "24px",
                  height: "24px",
                  borderRadius: "9999px",
                  backgroundColor: "var(--bg-surface)",
                  border: "1px solid var(--border-default)",
                  color: "var(--text-secondary)",
                  fontSize: "11px",
                  fontWeight: 600,
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                }}
              >
                {getInitials(userName)}
              </span>
              <span
                style={{
                  fontSize: "12px",
                  fontWeight: 600,
                  color: "var(--text-primary)",
                }}
              >
                {userName}
              </span>
              <span className={roleBadgeClass}>{roleLabel}</span>
            </div>

            {meData?.role !== "open" && (
              <button
                type="button"
                className="btn-secondary"
                style={{ height: "32px", padding: "0 10px", fontSize: "12px" }}
                onClick={handleSignOut}
              >
                <LogOut size={13} />
                <span>Sign out</span>
              </button>
            )}

            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "6px",
                height: "30px",
                padding: "0 10px",
                borderRadius: "var(--radius-sm)",
                backgroundColor: "var(--color-primary)",
                color: "#ffffff",
                fontSize: "12px",
                fontWeight: 700,
                letterSpacing: "-0.01em",
              }}
              title={BRANDING.subtitle || BRANDING.name}
            >
              <LayoutGrid size={13} />
              <span>{BRANDING.name}</span>
            </span>
          </div>
        </header>

        <main className="shell-content">
          <Outlet
            context={{
              activeTarget: effectiveTarget,
              targetsList,
              overviewData,
              overviewError,
              meData,
              refreshTick,
              refreshAll,
            }}
          />
        </main>
      </div>
    </div>
  );
}
