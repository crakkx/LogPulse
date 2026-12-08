"use client";

import React from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Menu,
  Moon,
  PanelLeft,
  PanelRight,
  Search,
  Sun,
  UploadCloud,
} from "lucide-react";
import { NAV_GROUPS, isNavActive } from "@/components/layout/Sidebar";
import { useTheme } from "@/components/layout/ThemeProvider";

export function TopBar({
  onToggleSidebar,
  onOpenMobile,
  rightPanelOpen,
  onToggleRightPanel,
  notificationCount,
}: {
  onToggleSidebar: () => void;
  onOpenMobile: () => void;
  rightPanelOpen: boolean;
  onToggleRightPanel: () => void;
  notificationCount: number;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const { theme, toggleTheme } = useTheme();
  const [quickQuery, setQuickQuery] = React.useState("");

  // Resolve current section + page title for SnowUI-style breadcrumbs
  let sectionTitle = "Overview";
  let pageTitle = "Dashboard";
  for (const grp of NAV_GROUPS) {
    for (const item of grp.items) {
      if (isNavActive(pathname, item.href)) {
        sectionTitle = grp.title;
        pageTitle = item.label;
      }
    }
  }
  if (pathname.startsWith("/results/") && pathname !== "/results") {
    sectionTitle = "Data";
    pageTitle = "Extraction Detail";
  } else if (pathname.startsWith("/analysis/anomalies/") && pathname !== "/analysis/anomalies") {
    sectionTitle = "Intelligence";
    pageTitle = "Anomaly Evidence";
  }

  const handleQuickSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (quickQuery.trim()) {
      router.push(`/results?q=${encodeURIComponent(quickQuery.trim())}`);
    } else {
      router.push("/results");
    }
  };

  return (
    <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-4 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)]/95 px-4 backdrop-blur-sm lg:px-6">
      {/* Left: Panel Toggles & Breadcrumbs */}
      <div className="flex items-center gap-2.5 min-w-0">
        <button
          type="button"
          onClick={onOpenMobile}
          aria-label="Open navigation menu"
          className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)] lg:hidden cursor-pointer"
        >
          <Menu className="h-4 w-4" strokeWidth={1.75} />
        </button>

        <button
          type="button"
          onClick={onToggleSidebar}
          aria-label="Toggle left sidebar"
          title="Toggle navigation sidebar"
          className="hidden rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)] lg:inline-flex cursor-pointer"
        >
          <PanelLeft className="h-4 w-4" strokeWidth={1.75} />
        </button>

        <nav
          aria-label="Breadcrumb"
          className="flex items-center gap-2 text-xs text-[var(--text-muted)] truncate"
        >
          <span className="hidden sm:inline">{sectionTitle}</span>
          <span className="hidden sm:inline">/</span>
          <span className="font-medium text-[var(--text-primary)] truncate">{pageTitle}</span>
        </nav>
      </div>

      {/* Right: Search, Theme Switcher, Activity Panel Toggle & Primary Action */}
      <div className="flex items-center gap-2">
        <form onSubmit={handleQuickSearch} className="relative hidden md:block">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--text-muted)]" />
          <input
            type="text"
            value={quickQuery}
            onChange={(e) => setQuickQuery(e.target.value)}
            placeholder="Jump to logs..."
            aria-label="Search extracted logs"
            className="h-8 w-44 rounded-lg bg-[var(--bg-surface)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] border border-[var(--border-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--accent-soft)]/30 lg:w-52"
          />
        </form>

        <button
          type="button"
          onClick={toggleTheme}
          aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
          title={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
          className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)] cursor-pointer"
        >
          {theme === "light" ? (
            <Moon className="h-4 w-4" strokeWidth={1.75} />
          ) : (
            <Sun className="h-4 w-4" strokeWidth={1.75} />
          )}
        </button>

        <button
          type="button"
          onClick={onToggleRightPanel}
          aria-label="Toggle right activity panel"
          title="Toggle activity & alerts panel"
          className={`relative rounded-lg p-1.5 transition-colors cursor-pointer ${
            rightPanelOpen
              ? "bg-[var(--bg-muted)] text-[var(--text-primary)]"
              : "text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)]"
          }`}
        >
          <PanelRight className="h-4 w-4" strokeWidth={1.75} />
          {notificationCount > 0 && (
            <span className="absolute right-1 top-1 h-1.5 w-1.5 rounded-full bg-rose-500" />
          )}
        </button>

        <Link
          href="/upload"
          className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[var(--accent-primary)] px-3 text-xs font-medium text-[var(--accent-primary-fg)] hover:opacity-90 transition-opacity"
        >
          <UploadCloud className="h-3.5 w-3.5" strokeWidth={1.75} />
          <span className="hidden sm:inline">Upload Logs</span>
        </Link>
      </div>
    </header>
  );
}
