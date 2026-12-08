"use client";

import React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  BookOpen,
  Cpu,
  Database,
  FileSearch,
  FileText,
  Gauge,
  GitMerge,
  History,
  LayoutDashboard,
  Layers,
  Lightbulb,
  MessageSquare,
  SearchCheck,
  Sliders,
  TrendingUp,
  UploadCloud,
  Workflow,
  X,
} from "lucide-react";
import { cn } from "@/lib/utils";

export const NAV_GROUPS = [
  {
    title: "Overview",
    items: [{ href: "/", label: "Dashboard", icon: LayoutDashboard }],
  },
  {
    title: "Data",
    items: [
      { href: "/upload", label: "Upload Logs", icon: UploadCloud },
      { href: "/explore", label: "Dataset Exploration", icon: BarChart3 },
      { href: "/results", label: "Log Explorer", icon: FileSearch },
    ],
  },
  {
    title: "Intelligence",
    items: [
      { href: "/analysis", label: "Analysis Runs", icon: Sliders },
      { href: "/analysis/orchestration", label: "Agent Orchestration", icon: Workflow },
      { href: "/analysis/anomalies", label: "Anomalies", icon: AlertTriangle },
      { href: "/analysis/events", label: "Event Intelligence", icon: Layers },
      { href: "/analysis/metrics", label: "Metric Intelligence", icon: Gauge },
      { href: "/analysis/evidence", label: "Evidence Explorer", icon: SearchCheck },
      { href: "/analysis/summary", label: "Day 1 Summary", icon: FileText },
    ],
  },
  {
    title: "Day 2 Intelligence",
    items: [
      { href: "/analysis/correlation", label: "Event Correlation", icon: GitMerge },
      { href: "/analysis/predictions", label: "Incident Predictions", icon: TrendingUp },
      { href: "/analysis/recommendations", label: "Recommendations", icon: Lightbulb },
      { href: "/analysis/advisor", label: "AI Advisor", icon: MessageSquare },
    ],
  },
  {
    title: "Management",
    items: [
      { href: "/parsers", label: "Parser Registry", icon: BookOpen },
      { href: "/schema", label: "Schema Registry", icon: Database },
      { href: "/history", label: "Processing History", icon: History },
    ],
  },
];

export function isNavActive(pathname: string, href: string): boolean {
  if (href === "/" || href === "/analysis") return pathname === href;
  return pathname === href || pathname.startsWith(href + "/");
}

function SidebarContent({
  pathname,
  health,
  onNavigate,
  onCloseMobile,
}: {
  pathname: string;
  health: { status: string; llm_provider: string; llm_model: string } | null;
  onNavigate?: () => void;
  onCloseMobile?: () => void;
}) {
  return (
    <div className="flex h-full flex-col bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      {/* Brand Header */}
      <div className="flex h-14 items-center justify-between px-4">
        <Link href="/" className="flex items-center gap-2.5" onClick={onNavigate}>
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]">
            <Activity className="h-4 w-4" strokeWidth={2} />
          </div>
          <span className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
            LogPulse
          </span>
        </Link>
        {onCloseMobile ? (
          <button
            onClick={onCloseMobile}
            aria-label="Close navigation"
            className="rounded-lg p-1 text-[var(--text-muted)] hover:bg-[var(--bg-muted)] lg:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        ) : null}
      </div>

      {/* Grouped Navigation */}
      <nav className="flex-1 space-y-5 overflow-y-auto px-3 py-3" aria-label="Primary Navigation">
        {NAV_GROUPS.map((group) => (
          <div key={group.title}>
            <div className="mb-1.5 px-2.5 text-[11px] font-medium text-[var(--text-muted)]">
              {group.title}
            </div>
            <div className="space-y-0.5">
              {group.items.map((item) => {
                const Icon = item.icon;
                const active = isNavActive(pathname, item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={onNavigate}
                    className={cn(
                      "group relative flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs transition-colors",
                      active
                        ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)]"
                    )}
                  >
                    {active && (
                      <span className="absolute left-0 top-2 bottom-2 w-[3px] rounded-full bg-[var(--accent-primary)]" />
                    )}
                    <Icon
                      className={cn(
                        "h-4 w-4 shrink-0",
                        active
                          ? "text-[var(--text-primary)]"
                          : "text-[var(--text-muted)] group-hover:text-[var(--text-primary)]"
                      )}
                      strokeWidth={1.75}
                    />
                    <span className="truncate">{item.label}</span>
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Runtime Telemetry Footer */}
      <div className="border-t border-[var(--border-subtle)] p-3.5 text-[11px] space-y-2">
        <div className="flex items-center justify-between text-[var(--text-secondary)]">
          <span>API Engine</span>
          <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                health?.status === "ok" ? "bg-emerald-500" : "bg-rose-500"
              )}
            />
            {health?.status === "ok" ? "Connected" : "Offline"}
          </span>
        </div>
        <div className="flex items-center gap-1.5 rounded-lg bg-[var(--bg-surface)] px-2.5 py-2 text-[var(--text-secondary)]">
          <Cpu className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
          <span className="truncate text-[11px] font-medium">
            {health ? `${health.llm_provider} · ${health.llm_model}` : "Detecting runtime..."}
          </span>
        </div>
      </div>
    </div>
  );
}

export function Sidebar({
  collapsed,
  mobileOpen,
  onCloseMobile,
  health,
}: {
  collapsed: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  health: { status: string; llm_provider: string; llm_model: string } | null;
}) {
  const pathname = usePathname();

  return (
    <>
      {!collapsed && (
        <aside className="hidden w-56 shrink-0 border-r border-[var(--border-subtle)] lg:block">
          <div className="sticky top-0 h-screen">
            <SidebarContent pathname={pathname} health={health} />
          </div>
        </aside>
      )}

      {mobileOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/40 lg:hidden"
          onClick={onCloseMobile}
        >
          <aside
            className="h-full w-60 border-r border-[var(--border-subtle)] shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <SidebarContent
              pathname={pathname}
              health={health}
              onNavigate={onCloseMobile}
              onCloseMobile={onCloseMobile}
            />
          </aside>
        </div>
      )}
    </>
  );
}
