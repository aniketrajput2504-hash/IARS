import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ChevronLeft,
  ChevronRight,
  FileText,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  ScrollText,
  ShieldCheck,
  Sun,
  Upload,
  Users,
  X,
} from "lucide-react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";

import { healthApi } from "@/api/endpoints";
import { useAuth } from "@/context/AuthContext";
import { useTheme } from "@/context/ThemeContext";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { UserRole } from "@/types/api";

interface NavItem {
  label: string;
  to: string;
  icon: React.ComponentType<{ className?: string }>;
  roles: UserRole[];
}

const NAV_ITEMS: NavItem[] = [
  {
    label: "Dashboard",
    to: "/dashboard",
    icon: LayoutDashboard,
    roles: ["candidate", "interviewer", "admin"],
  },
  {
    label: "Upload Interview",
    to: "/upload",
    icon: Upload,
    roles: ["candidate", "interviewer", "admin"],
  },
  {
    label: "Resume Matcher",
    to: "/resumes",
    icon: FileText,
    roles: ["candidate", "interviewer", "admin"],
  },
  {
    label: "Users & Roles",
    to: "/admin/users",
    icon: Users,
    roles: ["admin"],
  },
  {
    label: "Assignments",
    to: "/admin/assignments",
    icon: ShieldCheck,
    roles: ["admin"],
  },
  {
    label: "Audit Logs",
    to: "/admin/audit-logs",
    icon: ScrollText,
    roles: ["admin"],
  },
];

export function AppShell() {
  const { user, logout } = useAuth();
  const { resolvedTheme, toggleTheme } = useTheme();
  const navigate = useNavigate();

  const [collapsed, setCollapsed] = React.useState(false);
  const [mobileOpen, setMobileOpen] = React.useState(false);

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: healthApi.getHealth,
    refetchInterval: 60_000,
    retry: false,
  });

  const visibleNav = React.useMemo(
    () => NAV_ITEMS.filter((item) => user && item.roles.includes(user.role)),
    [user]
  );

  const handleLogout = async () => {
    navigate("/login", { replace: true, state: null });
    await logout();
  };

  const healthStatus = healthQuery.data?.status ?? (healthQuery.isError ? "degraded" : "checking");

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          "hidden shrink-0 border-r border-border bg-card transition-all duration-150 lg:flex lg:flex-col",
          collapsed ? "w-[70px]" : "w-64"
        )}
      >
        <div className="flex h-16 items-center justify-between border-b border-border px-4">
          <div className="flex items-center gap-2.5 overflow-hidden">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary text-xs font-bold text-primary-foreground">
              IA
            </div>
            {!collapsed ? (
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold tracking-tight">IARS</p>
                <p className="truncate text-[11px] text-muted-foreground">Interview Intelligence</p>
              </div>
            ) : null}
          </div>
          <button
            type="button"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setCollapsed((prev) => !prev)}
            className="rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </button>
        </div>

        <nav aria-label="Primary navigation" className="flex-1 space-y-1 p-3">
          {visibleNav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              title={collapsed ? item.label : undefined}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                  isActive
                    ? "bg-primary/10 text-primary"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground",
                  collapsed && "justify-center px-2"
                )
              }
            >
              <item.icon className="h-4 w-4 shrink-0" />
              {!collapsed ? <span>{item.label}</span> : null}
            </NavLink>
          ))}
        </nav>

        <div className="border-t border-border p-3">
          <div
            className={cn(
              "flex items-center gap-2 rounded-lg bg-muted/60 px-2.5 py-2 text-xs",
              collapsed && "justify-center px-0"
            )}
          >
            <Activity
              className={cn(
                "h-3.5 w-3.5 shrink-0",
                healthStatus === "healthy"
                  ? "text-emerald-600 dark:text-emerald-400"
                  : healthStatus === "checking"
                    ? "text-muted-foreground"
                    : "text-amber-600 dark:text-amber-400"
              )}
            />
            {!collapsed ? (
              <span className="truncate text-muted-foreground">
                API: <strong className="font-medium text-foreground capitalize">{healthStatus}</strong>
              </span>
            ) : null}
          </div>
        </div>
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen ? (
        <div
          className="fixed inset-0 z-50 flex lg:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
        >
          <div className="fixed inset-0 bg-black/50" onClick={() => setMobileOpen(false)} />
          <div className="relative z-10 flex w-64 flex-col border-r border-border bg-card">
            <div className="flex h-16 items-center justify-between border-b border-border px-4">
              <span className="text-sm font-semibold">IARS Navigation</span>
              <button
                type="button"
                aria-label="Close navigation"
                onClick={() => setMobileOpen(false)}
                className="rounded-md p-1 text-muted-foreground hover:bg-muted"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <nav className="flex-1 space-y-1 p-3">
              {visibleNav.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  onClick={() => setMobileOpen(false)}
                  className={({ isActive }) =>
                    cn(
                      "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium",
                      isActive
                        ? "bg-primary/10 text-primary"
                        : "text-muted-foreground hover:bg-muted hover:text-foreground"
                    )
                  }
                >
                  <item.icon className="h-4 w-4 shrink-0" />
                  <span>{item.label}</span>
                </NavLink>
              ))}
            </nav>
          </div>
        </div>
      ) : null}

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-border bg-card/95 px-4 backdrop-blur sm:px-6">
          <div className="flex items-center gap-3">
            <Button
              variant="ghost"
              size="icon"
              className="lg:hidden"
              aria-label="Open navigation menu"
              onClick={() => setMobileOpen(true)}
            >
              <Menu className="h-5 w-5" />
            </Button>
            <div className="hidden sm:block">
              <p className="text-sm font-medium text-foreground">
                Interview Intelligence Workspace
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <Button
              variant="ghost"
              size="icon"
              aria-label={`Switch to ${resolvedTheme === "dark" ? "light" : "dark"} mode`}
              onClick={toggleTheme}
              title="Toggle theme"
            >
              {resolvedTheme === "dark" ? (
                <Sun className="h-4 w-4" />
              ) : (
                <Moon className="h-4 w-4" />
              )}
            </Button>

            {user ? (
              <div className="flex items-center gap-2.5 rounded-lg border border-border bg-background px-3 py-1.5">
                <div className="hidden text-right sm:block">
                  <p className="text-xs font-medium leading-none">{user.full_name}</p>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">{user.email}</p>
                </div>
                <Badge variant="default" className="capitalize">
                  {user.role}
                </Badge>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label="Sign out"
                  title="Sign out"
                  onClick={handleLogout}
                  className="h-7 w-7 text-muted-foreground hover:text-destructive"
                >
                  <LogOut className="h-3.5 w-3.5" />
                </Button>
              </div>
            ) : null}
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
