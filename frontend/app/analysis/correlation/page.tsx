"use client";

import React, { Suspense, useEffect, useState } from "react";
import { GitMerge, Clock, Server, AlertTriangle } from "lucide-react";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner } from "@/components/ui/primitives";

type CorrelationGroup = {
  id: string;
  group_label: string;
  affected_services: string[];
  anomaly_ids: string[];
  window_start: string | null;
  window_end: string | null;
  correlation_type: string;
  event_timeline: Array<{
    anomaly_id: string;
    service: string;
    severity: string;
    title: string;
    window_start: string | null;
    anomaly_score: number;
    detected_by: string[];
  }>;
  context_enrichment: {
    total_anomalies?: number;
    services_affected?: number;
    severity_distribution?: Record<string, number>;
    causal_hypothesis?: string;
  };
};

function correlationTypeLabel(t: string) {
  if (t === "cross_service_temporal") return "Cross-Service";
  if (t === "single_service_severity_spike") return "Severity Spike";
  return t;
}

function severityColor(s: string) {
  if (s === "critical") return "bg-rose-500/15 text-rose-600 border-rose-500/30";
  if (s === "high") return "bg-orange-500/15 text-orange-600 border-orange-500/30";
  if (s === "medium") return "bg-amber-500/15 text-amber-600 border-amber-500/30";
  return "bg-slate-500/15 text-slate-600 border-slate-500/30";
}

function CorrelationContent() {
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [groups, setGroups] = useState<CorrelationGroup[]>([]);
  const [fetching, setFetching] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedRun) return;
    setFetching(true);
    setFetchError(null);
    fetch(`${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"}/api/v1/analysis/runs/${selectedRun.id}/correlation`)
      .then((r) => r.json())
      .then((d) => setGroups(d.groups || []))
      .catch((e) => setFetchError(String(e)))
      .finally(() => setFetching(false));
  }, [selectedRun]);

  return (
    <div>
      <AnalysisHeaderBar
        title="Event Correlation"
        subtitle="Cross-service anomaly clustering, temporal event timelines, and causal relationship mapping."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => { void reload(); }}
      />

      {(error || fetchError) && <ErrorBanner message={error || fetchError || ""} />}

      {!loading && !selectedRun ? (
        <EmptyState title="No analysis run selected" description="Start an analysis run to see correlated events." />
      ) : fetching ? (
        <div className="py-12 text-center text-xs text-[var(--text-muted)]">Loading correlation data...</div>
      ) : groups.length === 0 ? (
        <EmptyState
          title="No correlation groups yet"
          description="Correlation groups appear after the Day 2 Correlation Agent completes. Start or wait for an analysis run."
        />
      ) : (
        <div className="space-y-4">
          <div className="grid grid-cols-3 gap-4">
            <Card>
              <CardContent className="pt-4">
                <div className="text-2xl font-bold text-[var(--text-primary)]">{groups.length}</div>
                <div className="text-xs text-[var(--text-secondary)]">Correlation Groups</div>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <div className="text-2xl font-bold text-[var(--text-primary)]">
                  {[...new Set(groups.flatMap((g) => g.affected_services))].length}
                </div>
                <div className="text-xs text-[var(--text-secondary)]">Affected Services</div>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <div className="text-2xl font-bold text-[var(--text-primary)]">
                  {groups.reduce((sum, g) => sum + g.anomaly_ids.length, 0)}
                </div>
                <div className="text-xs text-[var(--text-secondary)]">Correlated Anomalies</div>
              </CardContent>
            </Card>
          </div>

          {groups.map((group) => (
            <Card key={group.id} className="overflow-hidden">
              <CardHeader
                className="cursor-pointer select-none"
                onClick={() => setExpanded(expanded === group.id ? null : group.id)}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2 min-w-0">
                    <GitMerge className="h-4 w-4 shrink-0 text-[var(--accent-primary)]" />
                    <CardTitle className="text-sm">{group.group_label}</CardTitle>
                  </div>
                  <Badge variant="muted">{correlationTypeLabel(group.correlation_type)}</Badge>
                </div>
                <CardDescription className="mt-1 flex flex-wrap gap-3 text-[11px]">
                  <span className="flex items-center gap-1"><Server className="h-3 w-3" />{group.affected_services.length} services</span>
                  <span className="flex items-center gap-1"><AlertTriangle className="h-3 w-3" />{group.anomaly_ids.length} anomalies</span>
                  {group.window_start && (
                    <span className="flex items-center gap-1"><Clock className="h-3 w-3" />{group.window_start?.slice(0, 19)}</span>
                  )}
                </CardDescription>
                {group.context_enrichment?.causal_hypothesis && (
                  <p className="mt-2 text-xs text-[var(--text-secondary)] italic">
                    {group.context_enrichment.causal_hypothesis}
                  </p>
                )}
              </CardHeader>

              {expanded === group.id && (
                <CardContent className="border-t border-[var(--border-subtle)] pt-4">
                  <div className="mb-3 flex flex-wrap gap-1.5">
                    {group.affected_services.map((svc) => (
                      <span key={svc} className="inline-flex items-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-secondary)]">
                        {svc}
                      </span>
                    ))}
                  </div>

                  <div className="text-xs font-semibold text-[var(--text-secondary)] mb-2">Event Timeline</div>
                  <div className="space-y-1.5 max-h-64 overflow-y-auto">
                    {group.event_timeline.map((e, i) => (
                      <div key={e.anomaly_id || i} className="flex items-center gap-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-xs">
                        <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-medium ${severityColor(e.severity)}`}>
                          {e.severity}
                        </span>
                        <span className="font-medium text-[var(--text-primary)] truncate flex-1">{e.title}</span>
                        <span className="shrink-0 text-[var(--text-muted)]">{e.service}</span>
                        <span className="shrink-0 tabular-nums text-[var(--text-muted)]">{e.window_start?.slice(11, 19) ?? "—"}</span>
                      </div>
                    ))}
                  </div>

                  {group.context_enrichment?.severity_distribution && (
                    <div className="mt-3 flex gap-3 text-[11px]">
                      {Object.entries(group.context_enrichment.severity_distribution).map(([sev, cnt]) => (
                        <span key={sev} className={`rounded border px-2 py-0.5 ${severityColor(sev)}`}>
                          {sev}: {cnt}
                        </span>
                      ))}
                    </div>
                  )}
                </CardContent>
              )}
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

export default function CorrelationPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-[var(--text-muted)]">Loading correlation...</div>}>
      <CorrelationContent />
    </Suspense>
  );
}
