import { Link, useLocation } from "react-router-dom";
import { useUser, useClerk } from "@clerk/react";
import { motion } from "motion/react";
import {
  Database,
  Share2,
  FileOutput,
  BarChart3,
  Activity,
  Plug,
  ShieldCheck,
  Settings as SettingsIcon,
  LogOut,
  UserRound,
} from "lucide-react";

function GithubMark() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
  SidebarSeparator,
} from "@/components/ui/sidebar";
import { ProjectSwitcher } from "@/components/project-switcher";
import { ThemeToggle } from "@/components/theme-toggle";
import { ContinuumMark } from "@/components/continuum-mark";
import { BuiltBy } from "@/components/built-by";
import { useOnboarding } from "@/lib/onboarding-context";

const NAV_GROUPS = [
  {
    label: "Knowledge",
    links: [
      { href: "/dashboard", label: "Graph", icon: Share2, gated: true, adminOnly: false },
      { href: "/dashboard/memory", label: "Entries", icon: Database, gated: true, adminOnly: false },
      { href: "/dashboard/export", label: "Export", icon: FileOutput, gated: true, adminOnly: false },
    ],
  },
  {
    label: "Insights",
    links: [
      { href: "/dashboard/usage", label: "Usage", icon: BarChart3, gated: true, adminOnly: false },
      { href: "/dashboard/activity", label: "Activity", icon: Activity, gated: true, adminOnly: false },
    ],
  },
  {
    label: "Setup",
    links: [
      { href: "/dashboard/connections", label: "Connections", icon: Plug, gated: false, adminOnly: false },
      { href: "/dashboard/settings", label: "Settings", icon: SettingsIcon, gated: false, adminOnly: false },
      { href: "/dashboard/admin", label: "Admin", icon: ShieldCheck, gated: false, adminOnly: true },
    ],
  },
];

export function DashboardSidebar() {
  const { pathname } = useLocation();
  const { user } = useUser();
  const { signOut } = useClerk();
  const { isNewUser } = useOnboarding();
  const isAdmin = Boolean((user?.publicMetadata as { isAdmin?: boolean } | undefined)?.isAdmin);

  return (
    <Sidebar collapsible="icon">
      <SidebarHeader>
        <Link
          to="/dashboard"
          className="flex items-center gap-2 px-2 py-1.5 font-heading font-semibold text-lg tracking-tight text-primary group-data-[collapsible=icon]:justify-center"
        >
          <ContinuumMark className="size-4 shrink-0" />
          <span className="text-foreground group-data-[collapsible=icon]:hidden">Continuum</span>
        </Link>
        <div className="group-data-[collapsible=icon]:hidden">
          <ProjectSwitcher />
        </div>
      </SidebarHeader>

      <SidebarContent>
        {NAV_GROUPS.map((group) => {
          const visible = group.links.filter((link) => !(link.adminOnly && !isAdmin));
          if (visible.length === 0) return null;

          return (
            <SidebarGroup key={group.label}>
              <SidebarGroupLabel>{group.label}</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  {visible.map((link) => {
                    const active =
                      link.href === "/dashboard"
                        ? pathname === "/dashboard"
                        : pathname.startsWith(link.href);
                    const disabled = link.gated && isNewUser;

                    if (disabled) {
                      return (
                        <SidebarMenuItem key={link.href}>
                          <SidebarMenuButton
                            disabled
                            tooltip="Connect a client first"
                            className="relative cursor-not-allowed opacity-50"
                          >
                            <link.icon className="relative" />
                            <span className="relative">{link.label}</span>
                          </SidebarMenuButton>
                        </SidebarMenuItem>
                      );
                    }

                    return (
                      <SidebarMenuItem key={link.href}>
                        <SidebarMenuButton
                          asChild
                          isActive={active}
                          tooltip={link.label}
                          className="relative data-active:bg-transparent"
                        >
                          <Link to={link.href}>
                            {active && (
                              <motion.span
                                layoutId="sidebar-active-pill"
                                className="absolute inset-0 rounded-md bg-sidebar-accent"
                                transition={{ duration: 0.15, ease: "easeOut" }}
                              />
                            )}
                            <link.icon className="relative" />
                            <span className="relative flex items-center gap-1.5">
                              {link.label}
                              {link.href === "/dashboard/connections" && isNewUser && (
                                <span
                                  className="size-1.5 rounded-full bg-primary animate-pulse"
                                  aria-label="Start here"
                                />
                              )}
                            </span>
                          </Link>
                        </SidebarMenuButton>
                      </SidebarMenuItem>
                    );
                  })}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          );
        })}
      </SidebarContent>

      <SidebarSeparator />

      <SidebarFooter>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-2 pb-1 font-mono text-[10px] text-muted-foreground group-data-[collapsible=icon]:hidden">
          <BuiltBy />
          <span aria-hidden>·</span>
          <Link to="/privacy" className="underline-offset-2 transition-colors hover:text-foreground hover:underline">
            Privacy
          </Link>
        </div>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild tooltip="GitHub">
              <a href="https://github.com/SSShogunn/continuum" target="_blank" rel="noopener noreferrer">
                <GithubMark />
                <span>GitHub</span>
              </a>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
        <div className="flex items-center justify-between gap-2 px-2 py-1.5 group-data-[collapsible=icon]:flex-col group-data-[collapsible=icon]:px-0">
          <Link
            to="/dashboard/settings"
            title="Account settings"
            className="flex size-8 shrink-0 items-center justify-center overflow-hidden rounded-full border bg-secondary/40 text-xs font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            {user?.hasImage ? (
              <img src={user.imageUrl} alt="" className="size-full object-cover" />
            ) : (
              <UserRound className="size-4 text-primary" />
            )}
          </Link>
          <div className="flex items-center gap-1">
            <ThemeToggle />
            <button
              type="button"
              onClick={() => signOut({ redirectUrl: "/" })}
              title="Log out"
              className="flex items-center justify-center rounded-md border bg-secondary/40 size-8 text-muted-foreground hover:bg-secondary hover:text-foreground transition-colors"
            >
              <LogOut className="size-4" />
            </button>
          </div>
        </div>
      </SidebarFooter>

      <SidebarRail />
    </Sidebar>
  );
}
