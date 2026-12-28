import { useEffect, useState } from "react";
import {
  Link,
  Outlet,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import {
  Activity,
  Bot,
  ChevronDown,
  ChevronRight,
  FolderKanban,
  GitBranch,
  KeyRound,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Menu,
  Network,
  PanelLeft,
  Plug,
  PlusCircle,
  Puzzle,
  ScrollText,
  Search,
  Settings,
  Shield,
  ShieldAlert,
  Sparkles,
  Users,
  Workflow,
  X,
  BookOpen,
} from "lucide-react";
import {
  getHostFromUrl,
  overview as fetchOverviewApi,
  setActiveTarget as storeActiveTarget,
  targets as fetchTargetsApi,
  type AppRole,
  type MeResponse,
  type OverviewResponse,
  type TargetSummary,
} from "../api";
import { BRANDING } from "../branding";
import { useAuth } from "./authStore";

export interface ShellOutletContext {
  activeTarget: string;
  targetsList: TargetSummary[];
  meData: MeResponse | null;
  overviewData: OverviewResponse | null;
  refreshTick: number;
  refreshAll: () => void;
}

function getInitials(name?: string | null): string {
  const clean = (name ?? "").trim();
  if (!clean) return "LU";
  const parts = clean.split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return clean.slice(0, 2).toUpperCase();
}

function getPrimaryRoleBadge(roles?: AppRole[]): {
  label: string;
  className: string;
} {
  if (!roles || roles.length === 0) {
    return { label: "No role", className: "badge badge-grey" };
  }
  if (roles.includes("admin") || roles.includes("approver")) {
    return { label: "Owner", className: "badge badge-blue" };
  }
  if (roles.includes("operator")) {
    return { label: "Operator", className: "badge badge-grey" };
  }
  return { label: "Viewer", className: "badge badge-grey" };
}

function computeBreadcrumb(
  pathname: string,
  activeTarget: string
): { label: string; to?: string }[] {
  const crumbs: { label: string; to?: string }[] = [{ label: "Home", to: "/" }];
  if (pathname === "/" || pathname === "") {
    crumbs.push({ label: "Dashboard" });
    return crumbs;
  }
  if (pathname === "/connectors") {
    crumbs.push({ label: "Connectors" });
    return crumbs;
  }
  if (
    pathname === "/connectors/new" ||
    pathname === "/connectors/slack/connect"
  ) {
    crumbs.push({ label: "Connectors", to: "/connectors" });
    crumbs.push({ label: "Slack", to: "/connectors" });
    crumbs.push({ label: "Add a connector" });
    return crumbs;
  }
  if (pathname.startsWith("/connectors/slack")) {
    crumbs.push({ label: "Connectors", to: "/connectors" });
    crumbs.push({ label: "Slack", to: "/connectors" });
    crumbs.push({ label: activeTarget || "Workspace" });
    return crumbs;
  }
  if (pathname === "/approvals") {
    crumbs.push({ label: "Needs Human Attention" });
    return crumbs;
  }
  if (pathname === "/capabilities") {
    crumbs.push({ label: "Capabilities" });
    return crumbs;
  }
  if (pathname === "/operations") {
    crumbs.push({ label: "Operations" });
    return crumbs;
  }
  if (pathname === "/audit") {
    crumbs.push({ label: "Audit" });
    return crumbs;
  }
  if (pathname === "/settings/access") {
    crumbs.push({ label: "Settings" });
    crumbs.push({ label: "Access" });
    return crumbs;
  }
  crumbs.push({ label: "Slack Connector" });
  return crumbs;
}

function DisabledNavItem({
  icon,
  label,
  indented = false,
}: {
  icon: React.ReactNode;
  label: string;
  indented?: boolean;
}) {
  return (
    <div
      title="Not active yet"
      aria-disabled="true"
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "8px",
        padding: indented ? "5px 10px 5px 26px" : "6px 10px",
        borderRadius: "6px",
        fontSize: indented ? "12px" : "13px",
        color: "#9ca3af",
        cursor: "not-allowed",
        userSelect: "none",
      }}
    >
      <span
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: "8px",
          minWidth: 0,
        }}
      >
        {icon}
        <span
          style={{
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          {label}
        </span>
      </span>
      <span
        style={{
          fontSize: "10px",
          fontWeight: 600,
          color: "#9ca3af",
          backgroundColor: "#f3f4f6",
          border: "1px solid #e5e7eb",
          borderRadius: "999px",
          padding: "1px 6px",
          flexShrink: 0,
        }}
      >
        Not active yet
      </span>
    </div>
  );
}

export function Shell() {
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { meData, signOut } = useAuth();

  const [targetsList, setTargetsList] = useState<TargetSummary[]>([]);
  const [activeTarget, setActiveTargetState] = useState<string>("");
  const [overviewData, setOverviewData] = useState<OverviewResponse | null>(
    null
  );
  const [refreshTick, setRefreshTick] = useState(0);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [kanbanOpen, setKanbanOpen] = useState(true);

  const isAdmin = Boolean(meData?.roles?.includes("admin"));

  const refreshAll = () => setRefreshTick((t) => t + 1);
  const closeMobileMenu = () => setMobileMenuOpen(false);

  useEffect(() => {
    let active = true;
    fetchTargetsApi()
      .then((list) => {
        if (!active) return;
        setTargetsList(list);
        const paramTarget = searchParams.get("target") || "";
        const matchParam = list.find((t) => t.name === paramTarget);
        const matchActive = list.find((t) => t.active);
        const chosen =
          matchParam?.name ?? matchActive?.name ?? list[0]?.name ?? "";
        if (chosen) {
          storeActiveTarget(chosen);
          setActiveTargetState(chosen);
          if (!paramTarget) {
            const next = new URLSearchParams(searchParams);
            next.set("target", chosen);
            setSearchParams(next, { replace: true });
          }
        }
      })
      .catch(() => {
        if (!active) return;
        setTargetsList([]);
      });
    return () => {
      active = false;
    };
  }, [searchParams, setSearchParams]);

  useEffect(() => {
    if (!activeTarget) return;
    let active = true;
    fetchOverviewApi(activeTarget)
      .then((ov) => {
        if (!active) return;
        setOverviewData(ov);
      })
      .catch(() => {
        if (!active) return;
        setOverviewData(null);
      });
    return () => {
      active = false;
    };
  }, [activeTarget, refreshTick]);

  const handleSelectTarget = (nextTarget: string) => {
    storeActiveTarget(nextTarget);
    setActiveTargetState(nextTarget);
    const next = new URLSearchParams(searchParams);
    next.set("target", nextTarget);
    setSearchParams(next, { replace: true });
    if (location.pathname.startsWith("/connectors/slack/")) {
      const parts = location.pathname.split("/").filter(Boolean);
      const sub = parts[3] ? `/${parts[3]}` : "";
      if (parts[2] && parts[2] !== "connect") {
        navigate(`/connectors/slack/${encodeURIComponent(nextTarget)}${sub}`);
      }
    }
    refreshAll();
  };

  const handleSignOut = async () => {
    await signOut();
    navigate("/login", { replace: true });
  };

  const workspaceTitle =
    overviewData?.workspace.name?.trim() || activeTarget || BRANDING.name;
  const workspaceHost =
    getHostFromUrl(overviewData?.workspace.url) ||
    overviewData?.workspace.team_id ||
    "Not connected";
  const pendingCount = overviewData?.pending_approvals ?? 0;
  const isSimulated = overviewData?.backend !== "live";
  const roleBadge = getPrimaryRoleBadge(meData?.roles);
  const breadcrumbs = computeBreadcrumb(location.pathname, activeTarget);

  const navLinkStyle = (active: boolean): React.CSSProperties => ({
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    gap: "10px",
    padding: "7px 10px",
    borderRadius: "6px",
    fontSize: "13px",
    fontWeight: active ? 600 : 500,
    color: active ? "#111827" : "#4b5563",
    backgroundColor: active ? "#e5e7eb" : "transparent",
    textDecoration: "none",
  });

  const sectionLabelStyle: React.CSSProperties = {
    fontSize: "11px",
    fontWeight: 600,
    letterSpacing: "0.06em",
    textTransform: "uppercase",
    color: "#6b7280",
    padding: "12px 10px 4px",
  };

  const connectorsActive = location.pathname.startsWith("/connectors");

  return (
    <div
      className={`app-shell-grid ${
        sidebarCollapsed ? "sidebar-collapsed" : ""
      }`}
    >
      {/* Far-left 56px icon rail matching Alias reference */}
      <nav className="app-rail" aria-label="Primary rail">
        <button
          type="button"
          aria-label={
            sidebarCollapsed
              ? "Expand navigation sidebar"
              : "Collapse navigation sidebar"
          }
          title={
            sidebarCollapsed
              ? "Expand navigation sidebar"
              : "Collapse navigation sidebar"
          }
          aria-expanded={!sidebarCollapsed}
          onClick={() => setSidebarCollapsed((c) => !c)}
          className="app-rail-btn"
        >
          <PanelLeft size={18} />
        </button>
        <Link
          to="/"
          aria-label="Dashboard"
          title="Dashboard"
          className={`app-rail-btn ${location.pathname === "/" ? "app-rail-btn-active" : ""}`}
        >
          <LayoutDashboard size={18} />
        </Link>
        <Link
          to="/connectors/slack/connect"
          aria-label="Connectors"
          title="Connectors"
          className={`app-rail-btn ${connectorsActive ? "app-rail-btn-active" : ""}`}
        >
          <Plug size={18} />
        </Link>
        <Link
          to="/approvals"
          aria-label="Needs Human Attention"
          title="Needs Human Attention"
          className={`app-rail-btn ${location.pathname === "/approvals" ? "app-rail-btn-active" : ""}`}
        >
          <ShieldAlert size={18} />
        </Link>
        <Link
          to="/operations"
          aria-label="Operations"
          title="Operations"
          className={`app-rail-btn ${location.pathname === "/operations" ? "app-rail-btn-active" : ""}`}
        >
          <Activity size={18} />
        </Link>
        {isAdmin && (
          <Link
            to="/settings/access"
            aria-label="Settings & Access"
            title="Settings & Access"
            className={`app-rail-btn ${location.pathname === "/settings/access" ? "app-rail-btn-active" : ""}`}
            style={{ marginTop: "auto" }}
          >
            <Settings size={18} />
          </Link>
        )}
      </nav>

      {/* 260px Workspace Sidebar */}
      <aside
        className={`app-sidebar ${mobileMenuOpen ? "mobile-open" : ""}`}
        aria-label="Workspace navigation"
      >
        <div
          style={{
            padding: "14px 14px 12px",
            borderBottom: "1px solid var(--border-default)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "10px",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "10px",
              minWidth: 0,
            }}
          >
            <div
              style={{
                width: "32px",
                height: "32px",
                borderRadius: "8px",
                backgroundColor: "var(--ref-primary)",
                color: "#ffffff",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontWeight: 700,
                fontSize: "13px",
                flexShrink: 0,
              }}
            >
              {getInitials(workspaceTitle)}
            </div>
            <div style={{ minWidth: 0 }}>
              <div
                style={{
                  fontSize: "13px",
                  fontWeight: 700,
                  color: "#111827",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {workspaceTitle}
              </div>
              <div
                className="mono"
                style={{
                  fontSize: "11px",
                  color: "#6b7280",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {workspaceHost}
              </div>
            </div>
          </div>
          {mobileMenuOpen && (
            <button
              type="button"
              className="btn-secondary"
              aria-label="Close navigation menu"
              style={{ width: "30px", height: "30px", padding: 0 }}
              onClick={closeMobileMenu}
            >
              <X size={16} />
            </button>
          )}
        </div>

        <nav style={{ padding: "6px 10px", flex: 1, overflowY: "auto" }}>
          <div style={sectionLabelStyle}>Home</div>
          <Link
            to="/"
            onClick={closeMobileMenu}
            style={navLinkStyle(location.pathname === "/")}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <LayoutDashboard size={15} /> Dashboard
            </span>
          </Link>
          <DisabledNavItem icon={<Users size={14} />} label="Identity Estate" />
          <DisabledNavItem icon={<Search size={14} />} label="Search" />
          <Link
            to="/connectors"
            onClick={closeMobileMenu}
            style={navLinkStyle(location.pathname === "/connectors")}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <Plug size={15} /> Connectors
            </span>
          </Link>
          <Link
            to="/connectors/slack/connect"
            onClick={closeMobileMenu}
            style={navLinkStyle(
              location.pathname === "/connectors/slack/connect" ||
                location.pathname === "/connectors/new"
            )}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <PlusCircle size={15} /> Add Slack connector
            </span>
          </Link>

          <div style={sectionLabelStyle}>Workbench</div>
          <button
            type="button"
            onClick={() => setKanbanOpen((v) => !v)}
            aria-expanded={kanbanOpen}
            style={{
              width: "100%",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              padding: "6px 10px",
              border: "none",
              background: "transparent",
              borderRadius: "6px",
              fontSize: "13px",
              fontWeight: 500,
              color: "#4b5563",
              cursor: "pointer",
            }}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <FolderKanban size={15} /> Kanban
            </span>
            {kanbanOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          </button>
          {kanbanOpen && (
            <div style={{ display: "flex", flexDirection: "column", gap: "1px" }}>
              <DisabledNavItem icon={<KeyRound size={13} />} label="AuthN/Z" indented />
              <DisabledNavItem icon={<GitBranch size={13} />} label="Federation" indented />
              <DisabledNavItem icon={<Users size={13} />} label="Directories" indented />
              <DisabledNavItem icon={<Shield size={13} />} label="Governance" indented />
              <DisabledNavItem icon={<Bot size={13} />} label="NHI/Agents" indented />
              <DisabledNavItem icon={<ShieldAlert size={13} />} label="Security" indented />
              <DisabledNavItem icon={<Activity size={13} />} label="Helpdesk" indented />
            </div>
          )}

          <Link
            to="/approvals"
            onClick={closeMobileMenu}
            style={navLinkStyle(location.pathname === "/approvals")}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <ShieldAlert size={15} /> Needs Human Attention
            </span>
            {pendingCount > 0 && (
              <span className="badge badge-amber">{pendingCount}</span>
            )}
          </Link>
          <Link
            to="/capabilities"
            onClick={closeMobileMenu}
            style={navLinkStyle(location.pathname === "/capabilities")}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <Puzzle size={15} /> Capabilities
            </span>
          </Link>
          <Link
            to="/operations"
            onClick={closeMobileMenu}
            style={navLinkStyle(location.pathname === "/operations")}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <ListChecks size={15} /> Operations
            </span>
          </Link>
          <Link
            to="/audit"
            onClick={closeMobileMenu}
            style={navLinkStyle(location.pathname === "/audit")}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
              <ScrollText size={15} /> Audit
            </span>
          </Link>

          <div style={sectionLabelStyle}>Agents</div>
          <DisabledNavItem icon={<Sparkles size={14} />} label="Alias Agents" />
          <DisabledNavItem icon={<Bot size={14} />} label="Agent Builder" />
          <DisabledNavItem icon={<Workflow size={14} />} label="Workflows" />

          <div style={sectionLabelStyle}>Projects</div>
          <DisabledNavItem icon={<FolderKanban size={14} />} label="All Projects" />

          <div style={sectionLabelStyle}>Knowledge</div>
          <DisabledNavItem icon={<BookOpen size={14} />} label="Institutional Knowledge" />
          <DisabledNavItem icon={<ScrollText size={14} />} label="Runbooks" />
          <DisabledNavItem icon={<Network size={14} />} label="Identity Graph" />

          <div style={sectionLabelStyle}>Settings</div>
          {isAdmin ? (
            <Link
              to="/settings/access"
              onClick={closeMobileMenu}
              style={navLinkStyle(location.pathname === "/settings/access")}
            >
              <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
                <Settings size={15} /> Access
              </span>
            </Link>
          ) : (
            <DisabledNavItem icon={<Settings size={14} />} label="Access" />
          )}
        </nav>

        {/* Sidebar Footer */}
        <div
          style={{
            padding: "12px 14px",
            borderTop: "1px solid var(--border-default)",
            display: "flex",
            flexDirection: "column",
            gap: "10px",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <span
              style={{
                width: "8px",
                height: "8px",
                borderRadius: "999px",
                backgroundColor: isSimulated ? "#22c55e" : "#d97706",
                flexShrink: 0,
              }}
            />
            {isSimulated ? (
              <span style={{ fontSize: "12px", color: "#374151" }}>
                Backend: simulated
              </span>
            ) : (
              <span
                style={{ fontSize: "12px", fontWeight: 700, color: "#b45309" }}
              >
                LIVE SLACK
              </span>
            )}
          </div>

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
                width: "28px",
                height: "28px",
                borderRadius: "999px",
                backgroundColor: "#e5e7eb",
                color: "#1f2937",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontSize: "11px",
                fontWeight: 700,
                flexShrink: 0,
              }}
            >
              {getInitials(meData?.display_name ?? meData?.email)}
            </div>
            <div style={{ minWidth: 0, flex: 1 }}>
              <div
                style={{
                  fontSize: "12px",
                  fontWeight: 600,
                  color: "#111827",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {meData?.display_name || meData?.email || "Local user"}
              </div>
              <div
                style={{
                  fontSize: "11px",
                  color: "#6b7280",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {meData?.email || roleBadge.label}
              </div>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Column */}
      <div className="app-main-col">
        <header className="app-topbar">
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "8px",
              minWidth: 0,
              flexWrap: "wrap",
            }}
          >
            <button
              type="button"
              className="btn-secondary mobile-nav-btn"
              aria-label="Open navigation menu"
              style={{ width: "32px", height: "32px", padding: 0 }}
              onClick={() => setMobileMenuOpen((v) => !v)}
            >
              <Menu size={16} />
            </button>

            <nav
              aria-label="Breadcrumb"
              style={{
                display: "flex",
                alignItems: "center",
                gap: "6px",
                flexWrap: "wrap",
                fontSize: "13px",
              }}
            >
              {breadcrumbs.map((crumb, idx) => (
                <span
                  key={`${crumb.label}-${idx}`}
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "6px",
                  }}
                >
                  {idx > 0 && <ChevronRight size={14} color="#9ca3af" />}
                  {crumb.to ? (
                    <Link
                      to={crumb.to}
                      style={{ color: "#6b7280", textDecoration: "none" }}
                    >
                      {crumb.label}
                    </Link>
                  ) : (
                    <span style={{ color: "#111827", fontWeight: 600 }}>
                      {crumb.label}
                    </span>
                  )}
                </span>
              ))}
            </nav>
          </div>

          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "10px",
              flexWrap: "wrap",
            }}
          >
            {targetsList.length > 0 && (
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "6px",
                  fontSize: "12px",
                  color: "#6b7280",
                }}
              >
                <span className="sidebar-hide-sm">Target</span>
                <select
                  aria-label="Active workspace target"
                  value={activeTarget}
                  onChange={(e) => handleSelectTarget(e.target.value)}
                  className="mono"
                  style={{
                    height: "32px",
                    padding: "0 8px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-default)",
                    backgroundColor: "#ffffff",
                    fontSize: "12px",
                    color: "#111827",
                  }}
                >
                  {targetsList.map((t) => (
                    <option key={t.name} value={t.name}>
                      {t.name} ({t.backend})
                    </option>
                  ))}
                </select>
              </label>
            )}

            <div
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "8px",
                padding: "4px 10px",
                borderRadius: "999px",
                border: "1px solid var(--border-default)",
                backgroundColor: "#ffffff",
              }}
            >
              <span
                style={{ fontSize: "12px", fontWeight: 600, color: "#111827" }}
              >
                {meData?.display_name || "Local user"}
              </span>
              <span className={roleBadge.className}>{roleBadge.label}</span>
            </div>

            {meData?.type === "user" && (
              <button
                type="button"
                className="btn-secondary"
                onClick={handleSignOut}
                style={{ height: "32px", padding: "0 10px", fontSize: "12px" }}
              >
                <LogOut size={14} /> Sign out
              </button>
            )}
          </div>
        </header>

        <main className="app-content">
          <Outlet
            context={{
              activeTarget,
              targetsList,
              meData,
              overviewData,
              refreshTick,
              refreshAll,
            }}
          />
        </main>
      </div>
    </div>
  );
}
