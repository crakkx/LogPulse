"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Download, Play, RefreshCw } from "lucide-react";
import { API_BASE } from "@/lib/api";
import { day2Fetch, type Day1RunOption, type Day2Summary } from "@/lib/day2";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorBanner, LoadingState, PageHeader } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

const TABS = [
  { href: "/analysis/day2", label: "Overview" },
  { href: "/analysis/day2/incidents", label: "Incidents" },
  { href: "/analysis/day2/predictions", label: "Predictions & Risk" },
  { href: "/analysis/day2/recommendations", label: "Recommendations" },
  { href: "/analysis/day2/advisor", label: "Advisor" },
];

export type Day2Ctx = { runId: string; summary: Day2Summary; reload: () => void };

export function Day2Shell({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle: string;
  children: (ctx: Day2Ctx) => React.ReactNode;
}) {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const urlRun = searchParams.get("runId") || "";
  const [runs, setRuns] = useState<Day1RunOption[]>([]);
  const [summary, setSummary] = useState<Day2Summary | null>(null);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [useLlm, setUseLlm] = useState(true);
  const [nonce, setNonce] = useState(0);

  const runId = urlRun || runs[0]?.analysis_run_id || "";

  useEffect(() => {
    let cancelled = false;
    day2Fetch<Day1RunOption[]>("/runs")
      .then((r) => {
        if (!cancelled) setRuns(r);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not load runs");
      });
    return () => {
      cancelled = true;
    };
  }, [nonce]);

  useEffect(() => {
    if (!runId) return;
    let cancelled = false;
    day2Fetch<Day2Summary>(`/runs/${runId}/summary`)
      .then((s) => {
        if (!cancelled) setSummary(s);
      })
      .catch(() => {
        if (!cancelled) setSummary(null);
      })
      .finally(() => {
        if (!cancelled) setLoadedFor(runId);
      });
    return () => {
      cancelled = true;
    };
  }, [runId, nonce]);

  const selectRun = (id: string) => {
    const qs = new URLSearchParams(searchParams.toString());
    qs.set("runId", id);
    router.push(`${pathname}?${qs.toString()}`);
  };

  const runDay2 = useCallback(async () => {
    if (!runId) return;
    setRunning(true);
    setError(null);
    try {
      await day2Fetch<Day2Summary>(`/runs/${runId}/run`, { method: "POST", body: JSON.stringify({ use_llm: useLlm }) });
      setNonce((n) => n + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Day 2 run failed");
    } finally {
      setRunning(false);
    }
  }, [runId, useLlm]);

  const current = runs.find((r) => r.analysis_run_id === runId);
  const loading = !!runId && loadedFor !== runId;
  const q = runId ? `?runId=${runId}` : "";

  return (
    <div className="space-y-5">
      <PageHeader
        title={title}
        description={subtitle}
        badge={summary?.as_of ? <Badge variant="warning">Replay up to {summary.as_of}</Badge> : undefined}
        actions={
          <>
            <select
              aria-label="Analysis run"
              className="h-9 max-w-[300px] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 text-xs text-[var(--text-primary)]"
              value={runId}
              onChange={(e) => selectRun(e.target.value)}
            >
              {runs.length === 0 && <option value="">No finished Day 1 runs</option>}
              {runs.map((r) => (
                <option key={r.analysis_run_id} value={r.analysis_run_id}>
                  {r.dataset}/{r.run_id} · {r.verified_anomalies} anomalies{r.has_day2 ? " · Day 2 ✓" : ""}
                </option>
              ))}
            </select>
            <label className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
              <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
              Use LLM
            </label>
            <Button size="sm" onClick={() => void runDay2()} disabled={!runId || running}>
              {running ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              {running ? "Running Day 2…" : current?.has_day2 ? "Re-run Day 2" : "Run Day 2"}
            </Button>
            {summary && (
              <a href={`${API_BASE}/api/v1/day2/runs/${runId}/report.md`} target="_blank" rel="noreferrer">
                <Button size="sm" variant="secondary">
                  <Download className="h-3.5 w-3.5" /> Report
                </Button>
              </a>
            )}
          </>
        }
      />

      <div className="flex flex-wrap gap-1 border-b border-[var(--border-subtle)]">
        {TABS.map((t) => (
          <Link
            key={t.href}
            href={`${t.href}${q}`}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-xs font-medium transition-colors",
              pathname === t.href
                ? "border-[var(--accent-primary)] text-[var(--text-primary)]"
                : "border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            )}
          >
            {t.label}
          </Link>
        ))}
      </div>

      {error && <ErrorBanner message={error} />}
      {runs.length === 0 && !error ? (
        <EmptyState
          title="No finished Day 1 run yet"
          description="Analyze a log file first (Analyze page), or run Day 1 from Analysis Runs. Day 2 builds on its anomalies."
          action={
            <Link href="/analyze">
              <Button size="sm">Analyze a log file</Button>
            </Link>
          }
        />
      ) : loading ? (
        <LoadingState rows={3} />
      ) : !summary ? (
        <EmptyState
          title="Day 2 has not been run for this analysis"
          description="Click “Run Day 2” to correlate anomalies into incidents, forecast risk, recommend actions and enable the advisor."
        />
      ) : (
        children({ runId, summary, reload: () => setNonce((n) => n + 1) })
      )}
    </div>
  );
}
