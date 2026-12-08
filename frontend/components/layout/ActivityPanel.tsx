"use client";

import React from "react";
import Link from "next/link";
import { AlertTriangle, CheckCircle2, FileText, Workflow, X } from "lucide-react";
import { formatDateTime } from "@/lib/utils";
import type { AnalysisRun, ProcessingJob } from "@/types";
import { StatusIndicator } from "@/components/ui/primitives";

export function ActivityPanel({
  open,
  onClose,
  recentJobs,
  recentRuns,
}: {
  open: boolean;
  onClose: () => void;
  recentJobs: ProcessingJob[];
  recentRuns: AnalysisRun[];
}) {
  if (!open) return null;

  const alerts = [
    ...recentRuns
      .filter((r) => r.verified_anomalies > 0 || r.status === "failed")
      .slice(0, 4)
      .map((r) => ({
        id: `run-${r.id}`,
        href: `/analysis/anomalies?runId=${encodeURIComponent(r.id)}`,
        title:
          r.status === "failed"
            ? `${r.dataset} analysis failed`
            : `${r.verified_anomalies} anomalies verified in ${r.dataset}`,
        time: r.completed_at || r.created_at,
        kind: r.status === "failed" ? ("error" as const) : ("warning" as const),
      })),
    ...recentJobs
      .filter((j) => j.format_drift_detected || j.status === "failed")
      .slice(0, 3)
      .map((j) => ({
        id: `job-${j.id}`,
        href: `/results/${j.id}`,
        title: j.format_drift_detected
          ? `Format drift warning: ${j.original_filename || j.run_id}`
          : `Extraction failed: ${j.original_filename || j.run_id}`,
        time: j.created_at,
        kind: j.status === "failed" ? ("error" as const) : ("warning" as const),
      })),
  ].slice(0, 5);

  return (
    <aside className="hidden w-72 shrink-0 border-l border-[var(--border-subtle)] bg-[var(--bg-canvas)] xl:block">
      <div className="sticky top-0 flex h-screen flex-col overflow-y-auto p-5 space-y-6">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-[var(--text-primary)]">Notifications</span>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close activity panel"
            className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Live System Notifications */}
        <div className="space-y-3">
          {alerts.length === 0 ? (
            <div className="flex items-start gap-2.5 text-xs text-[var(--text-secondary)]">
              <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-[var(--kpi-blue)] text-[var(--text-primary)]">
                <CheckCircle2 className="h-3.5 w-3.5" />
              </div>
              <div>
                <div className="font-medium text-[var(--text-primary)]">No active alerts</div>
                <div className="text-[11px] text-[var(--text-muted)]">
                  Verified runs and jobs are nominal
                </div>
              </div>
            </div>
          ) : (
            alerts.map((a) => (
              <Link
                key={a.id}
                href={a.href}
                className="group flex items-start gap-2.5 rounded-lg p-1.5 -mx-1.5 hover:bg-[var(--bg-muted)] transition-colors"
              >
                <div
                  className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-md ${
                    a.kind === "error"
                      ? "bg-[var(--status-error-bg)] text-[var(--status-error-fg)]"
                      : "bg-[var(--kpi-blue)] text-[var(--text-primary)]"
                  }`}
                >
                  <AlertTriangle className="h-3.5 w-3.5" strokeWidth={1.75} />
                </div>
                <div className="min-w-0">
                  <div className="truncate text-xs font-medium text-[var(--text-primary)] group-hover:underline">
                    {a.title}
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    {formatDateTime(a.time)}
                  </div>
                </div>
              </Link>
            ))
          )}
        </div>

        {/* Multi-Agent Analysis Runs */}
        <div className="space-y-3 border-t border-[var(--border-subtle)] pt-5">
          <div className="text-xs font-semibold text-[var(--text-primary)]">
            Agent Executions
          </div>
          {recentRuns.length === 0 ? (
            <div className="text-xs text-[var(--text-muted)]">No multi-agent runs started yet.</div>
          ) : (
            <div className="space-y-3">
              {recentRuns.slice(0, 5).map((r) => (
                <Link
                  key={r.id}
                  href={`/analysis/orchestration?runId=${encodeURIComponent(r.id)}`}
                  className="flex items-start gap-2.5 rounded-lg p-1.5 -mx-1.5 hover:bg-[var(--bg-muted)] transition-colors"
                >
                  <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[var(--kpi-lavender)] text-[var(--text-primary)]">
                    <Workflow className="h-3.5 w-3.5" strokeWidth={1.75} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-xs font-medium text-[var(--text-primary)]">
                        {r.dataset} · {r.run_id}
                      </span>
                    </div>
                    <div className="mt-0.5 flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                      <StatusIndicator status={r.status} />
                      <span className="tabular-nums">{r.verified_anomalies} verified</span>
                    </div>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </div>

        {/* Recent Processing Activity */}
        <div className="space-y-3 border-t border-[var(--border-subtle)] pt-5">
          <div className="text-xs font-semibold text-[var(--text-primary)]">
            Ingestion Activity
          </div>
          {recentJobs.length === 0 ? (
            <div className="text-xs text-[var(--text-muted)]">No files ingested yet.</div>
          ) : (
            <div className="space-y-3">
              {recentJobs.slice(0, 5).map((j) => (
                <Link
                  key={j.id}
                  href={`/results/${j.id}`}
                  className="flex items-start gap-2.5 rounded-lg p-1.5 -mx-1.5 hover:bg-[var(--bg-muted)] transition-colors"
                >
                  <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[var(--bg-surface)] text-[var(--text-secondary)]">
                    <FileText className="h-3.5 w-3.5" strokeWidth={1.75} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[11px] font-medium text-[var(--text-primary)]">
                      {j.original_filename || j.run_id}
                    </div>
                    <div className="mt-0.5 flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                      <StatusIndicator status={j.status} />
                      <span className="tabular-nums">{j.parsed_records.toLocaleString()} rows</span>
                    </div>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
