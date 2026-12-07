// Global shell: 232/64 left nav, 56 top bar with breadcrumb, 48 step rail on Import, Map, Plan.
import { useEffect, useState } from "react";
import {
  CircleHelp, CircleUser, Database, Inbox, LogOut,
  MessageSquare, Moon,
  PanelLeftClose, PanelLeftOpen, Settings, Sun, Table2, Workflow,
} from "lucide-react";
import { IconButton } from "./ui";

export type NavId = "chats" | "saved" | "settings" | "pipeline"
  | "browse" | "io";

export function useTheme(): ["light" | "dark", () => void] {
  const read = () => {
    try { return (localStorage.getItem("theme") as "light" | "dark") || "light"; } catch { return "light"; }
  };
  const [theme, setTheme] = useState<"light" | "dark">(read);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("theme", theme); } catch { /* storage blocked */ }
  }, [theme]);
  return [theme, () => setTheme((t) => (t === "dark" ? "light" : "dark"))];
}

function NavItem({ icon: I, label, active, count, onClick }: {
  icon: typeof Database; label: string; active?: boolean; count?: number | null; onClick: () => void;
}) {
  return (
    <button type="button" className={`navitem ${active ? "active" : ""}`} aria-current={active ? "page" : undefined} title={label} onClick={onClick}>
      <I size={16} aria-hidden="true" />
      <span className="label">{label}</span>
      {count ? <span className="count">{count}</span> : null}
    </button>
  );
}

export function Sidebar({ active, workspace, crosswalkCount, onNav, theme, onTheme, onSignOut }: {
  active: NavId; workspace: string; crosswalkCount: number | null;
  onNav: (n: NavId) => void; theme: "light" | "dark"; onTheme: () => void; onSignOut?: () => void;
}) {
  const [collapsed, setCollapsed] = useState(() => window.innerWidth <= 1024);
  return (
    <nav aria-label="Main" className={`sidenav ${collapsed ? "collapsed" : ""}`}>
      <div className="brand">
        {!collapsed && <span className="stack" style={{ gap: 0, minWidth: 0 }}><span className="name">Demand Planning</span><span className="t-caption muted">{workspace}</span></span>}
        <IconButton icon={collapsed ? PanelLeftOpen : PanelLeftClose} label={collapsed ? "Expand navigation" : "Collapse navigation"} size="sm" onClick={() => setCollapsed(!collapsed)} />
      </div>
      <div className="stack" style={{ gap: 2 }}>
        <NavItem icon={Database} label="Import Data" active={active === "saved"} count={crosswalkCount} onClick={() => onNav("saved")} />
        <NavItem icon={MessageSquare} label="Chats" active={active === "chats"} onClick={() => onNav("chats")} />
        <NavItem icon={Workflow} label="Pipeline" active={active === "pipeline"} onClick={() => onNav("pipeline")} />
        <NavItem icon={Table2} label="Modules" active={active === "browse"} onClick={() => onNav("browse")} />
        <NavItem icon={Inbox} label="History" active={active === "io"} onClick={() => onNav("io")} />
        <NavItem icon={Settings} label="Settings" active={active === "settings"} onClick={() => onNav("settings")} />
      </div>
      <div className="foot">
        <NavItem icon={theme === "dark" ? Sun : Moon} label={theme === "dark" ? "Light theme" : "Dark theme"} onClick={onTheme} />
        {onSignOut ? <NavItem icon={LogOut} label="Sign out" onClick={onSignOut} /> : <NavItem icon={CircleUser} label="Account" onClick={() => undefined} />}
      </div>
    </nav>
  );
}

export function TopBar({ workspace, here }: { workspace: string; here: string }) {
  return (
    <header className="topbar">
      <nav aria-label="Breadcrumb" className="crumbs">
        <span className="muted" style={{ whiteSpace: "nowrap" }}>{workspace}</span>
        <span aria-hidden="true" className="sep">/</span>
        <span className="here">{here}</span>
      </nav>
      <IconButton icon={CircleHelp} label="Help" onClick={() => window.open("https://github.com/northstarproductstudio-ops/MVP#readme", "_blank")} />
    </header>
  );
}
