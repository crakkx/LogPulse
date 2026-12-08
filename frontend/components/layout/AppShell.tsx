"use client";

import React, { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AnalysisRun, ProcessingJob } from "@/types";
import { Sidebar } from "@/components/layout/Sidebar";
import { TopBar } from "@/components/layout/TopBar";
import { ActivityPanel } from "@/components/layout/ActivityPanel";

export function AppShell({ children }: { children: React.ReactNode }) {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [rightPanelOpen, setRightPanelOpen] = useState(false);

  const [health, setHealth] = useState<{
    status: string;
    llm_provider: string;
    llm_model: string;
  } | null>(null);
  const [recentJobs, setRecentJobs] = useState<ProcessingJob[]>([]);
  const [recentRuns, setRecentRuns] = useState<AnalysisRun[]>([]);

  useEffect(() => {
    let cancelled = false;
    api
      .getHealth()
      .then((h) => {
        if (!cancelled) setHealth(h);
      })
      .catch(() => {
        if (!cancelled) setHealth(null);
      });

    Promise.all([
      api.listJobs(1, 6).catch(() => ({ items: [] as ProcessingJob[] })),
      api.listAnalysisRuns(6).catch(() => [] as AnalysisRun[]),
    ]).then(([jobsRes, runsRes]) => {
      if (!cancelled) {
        setRecentJobs(jobsRes.items);
        setRecentRuns(runsRes);
      }
    });

    return () => {
      cancelled = true;
    };
  }, []);

  const notificationCount =
    recentRuns.filter((r) => r.verified_anomalies > 0 || r.status === "failed").length +
    recentJobs.filter((j) => j.format_drift_detected || j.status === "failed").length;

  return (
    <div className="flex min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <Sidebar
        collapsed={sidebarCollapsed}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        health={health}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar
          onToggleSidebar={() => setSidebarCollapsed((v) => !v)}
          onOpenMobile={() => setMobileOpen(true)}
          rightPanelOpen={rightPanelOpen}
          onToggleRightPanel={() => setRightPanelOpen((v) => !v)}
          notificationCount={notificationCount}
        />

        <main className="flex-1 p-4 sm:p-6 lg:p-7">
          <div className="mx-auto max-w-[1440px]">{children}</div>
        </main>
      </div>

      <ActivityPanel
        open={rightPanelOpen}
        onClose={() => setRightPanelOpen(false)}
        recentJobs={recentJobs}
        recentRuns={recentRuns}
      />
    </div>
  );
}
