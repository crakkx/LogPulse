"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { RefreshCw, StopCircle } from "lucide-react";
import { api } from "@/lib/api";
import { Badge, statusVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/primitives";
import type { AnalysisRun } from "@/types";
import { cn } from "@/lib/utils";

const SUB_TABS = [
  { href: "/analysis", label: "Analysis Runs" },
  { href: "/analysis/orchestration", label: "Orchestration" },
  { href: "/analysis/anomalies", label: "Anomalies" },
  { href: "/analysis/events", label: "Event Intelligence" },
  { href: "/analysis/metrics", label: "Metric Intelligence" },
  { href: "/analysis/evidence", label: "Evidence Explorer" },
  { href: "/analysis/summary", label: "Reports" },
];

export function useSelectedAnalysisRun() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const urlRunId = searchParams.get("runId");

  const [runs, setRuns] = useState<AnalysisRun[]>([]);
  const [selectedRun, setSelectedRun] = useState<AnalysisRun | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchRunsData = async (targetFromUrl: string | null) => {
    const list = await api.listAnalysisRuns(30);
    const targetId = targetFromUrl || (list.length > 0 ? list[0].id : null);
    const detail = targetId ? await api.getAnalysisRun(targetId) : null;
    return { list, detail };
  };

  const loadRuns = async () => {
    setLoading(true);
    setError(null);
    try {
      const { list, detail } = await fetchRunsData(urlRunId);
      setRuns(list);
      setSelectedRun(detail);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load analysis runs");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    fetchRunsData(urlRunId)
      .then(({ list, detail }) => {
        if (!cancelled) {
          setRuns(list);
          setSelectedRun(detail);
          setError(null);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load analysis runs");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [urlRunId]);

  const selectRun = (id: string) => {
    const qs = new URLSearchParams(searchParams.toString());
    qs.set("runId", id);
    router.push(`${pathname}?${qs.toString()}`);
  };

  return { runs, selectedRun, setSelectedRun, loading, error, reload: loadRuns, selectRun };
}

export function AnalysisHeaderBar({
  title,
  subtitle,
  runs,
  selectedRun,
  onSelectRun,
  onRefresh,
  onCancelRun,
}: {
  title: string;
  subtitle: string;
  runs: AnalysisRun[];
  selectedRun: AnalysisRun | null;
  onSelectRun: (id: string) => void;
  onRefresh: () => void;
  onCancelRun?: () => void;
}) {
  const pathname = usePathname();
  const qSuffix = selectedRun ? `?runId=${encodeURIComponent(selectedRun.id)}` : "";
  const isTerminal =
    selectedRun &&
    ["completed", "completed_with_limitations", "requires_review", "failed", "cancelled"].includes(
      selectedRun.status
    );

  return (
    <div className="mb-6 space-y-4">
      <PageHeader
        title={title}
        description={subtitle}
        badge={
          selectedRun?.investigation_mode === "replay" ? (
            <Badge variant="warning">Historical Replay</Badge>
          ) : selectedRun && selectedRun.investigation_mode !== "day1" ? (
            <Badge variant="teal">Unified Day 1 + Day 2</Badge>
          ) : (
            <Badge variant="muted">Day 1 Scope</Badge>
          )
        }
        actions={
          <>
            <Select
              value={selectedRun?.id || ""}
              onChange={(e) => e.target.value && onSelectRun(e.target.value)}
              aria-label="Select Analysis Run"
              className="max-w-xs"
            >
              {runs.length === 0 && <option value="">No analysis runs yet</option>}
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.dataset} / {r.run_id} ({r.status}) — {r.verified_anomalies} verified
                </option>
              ))}
            </Select>

            {selectedRun && (
              <Badge variant={statusVariant(selectedRun.status)}>{selectedRun.status}</Badge>
            )}

            {selectedRun && !isTerminal && onCancelRun && (
              <Button variant="danger" size="sm" onClick={onCancelRun}>
                <StopCircle className="h-3.5 w-3.5" />
                Cancel
              </Button>
            )}

            <Button variant="secondary" size="sm" onClick={onRefresh}>
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
          </>
        }
      />

      <div className="flex flex-wrap gap-1 border-b border-[var(--border-subtle)] pb-2.5">
        {SUB_TABS.map((t) => {
          const active =
            pathname === t.href || (t.href !== "/analysis" && pathname.startsWith(t.href + "/"));
          return (
            <Link
              key={t.href}
              href={`${t.href}${t.href === "/analysis" ? "" : qSuffix}`}
              className={cn(
                "rounded-lg px-3 py-1.5 text-xs transition-colors",
                active
                  ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)]"
              )}
            >
              {t.label}
            </Link>
          );
        })}
      </div>
    </div>
  );
}
