"use client";

import React, { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { CheckCircle2, Info, ListChecks, ShieldAlert, Wrench } from "lucide-react";
import { api } from "@/lib/api";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge, severityVariant } from "@/components/ui/badge";
import { Select } from "@/components/ui/input";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner, FilterBar, LoadingState, StatusIndicator } from "@/components/ui/primitives";
import type { RecommendationRecordItem } from "@/types";

function RecommendationsContent() {
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [recs, setRecs] = useState<RecommendationRecordItem[]>([]);
  const [priorityFilter, setPriorityFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [recLoading, setRecLoading] = useState(false);

  const loadRecommendations = useCallback(async (runId: string) => {
    setRecLoading(true);
    try {
      const res = await api.listInvestigationRecommendations(runId, {
        priority: priorityFilter || undefined,
        action_type: typeFilter || undefined,
      });
      setRecs(res.items);
    } catch {
      setRecs([]);
    } finally {
      setRecLoading(false);
    }
  }, [priorityFilter, typeFilter]);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    api
      .listInvestigationRecommendations(selectedRun.id, {
        priority: priorityFilter || undefined,
        action_type: typeFilter || undefined,
      })
      .then((res) => {
        if (!cancelled) setRecs(res.items);
      })
      .catch(() => {
        if (!cancelled) setRecs([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun, priorityFilter, typeFilter]);

  return (
    <div className="space-y-6">
      <AnalysisHeaderBar
        title="Actionable Recommendations"
        subtitle="Non-disruptive diagnostics prioritized ahead of approval-gated mitigations with verified log evidence."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          if (selectedRun) void loadRecommendations(selectedRun.id);
        }}
      />

      <FilterBar>
        <Select
          value={priorityFilter}
          onChange={(e) => setPriorityFilter(e.target.value)}
          className="h-8 text-xs"
        >
          <option value="">All Priorities</option>
          <option value="critical">Critical</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </Select>
        <Select
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          className="h-8 text-xs"
        >
          <option value="">All Action Types</option>
          <option value="diagnostic">Diagnostic (Safe)</option>
          <option value="mitigation">Mitigation (Approval Required)</option>
        </Select>
        <div className="ml-auto flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
          <Info className="h-3.5 w-3.5" />
          Automatic infrastructure execution is disabled.
        </div>
      </FilterBar>

      {error && <ErrorBanner message={error} />}

      {(loading || recLoading) && recs.length === 0 ? (
        <LoadingState rows={3} />
      ) : recs.length === 0 ? (
        <EmptyState
          icon={ListChecks}
          title="No recommendations generated for this run"
          description="Either no incidents or elevated risks triggered recommendations, or the selected run is Day 1 only."
        />
      ) : (
        <div className="space-y-4">
          {recs.map((rec) => (
            <Card key={rec.recommendation_id}>
              <CardHeader className="border-b border-[var(--border-subtle)] pb-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-semibold">{rec.recommendation_id}</span>
                      <Badge variant={severityVariant(rec.priority)}>{rec.priority}</Badge>
                      <Badge variant={rec.action_type === "diagnostic" ? "teal" : "warning"}>
                        {rec.action_type === "diagnostic" ? "diagnostic" : "mitigation"}
                      </Badge>
                      {rec.requires_human_approval ? (
                        <Badge variant="error">Human Approval Required</Badge>
                      ) : (
                        <Badge variant="muted">Safe Read-Only Check</Badge>
                      )}
                      <StatusIndicator status={rec.validation_status} />
                    </div>
                    <CardTitle className="text-sm">{rec.action}</CardTitle>
                    <CardDescription>{rec.knowledge_source}</CardDescription>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    {rec.incident_id && (
                      <Link
                        href={`/analysis/correlations?runId=${encodeURIComponent(selectedRun?.id || "")}`}
                      >
                        <Badge variant="accent" className="font-mono hover:underline">
                          {rec.incident_id}
                        </Badge>
                      </Link>
                    )}
                    {rec.prediction_id && (
                      <Link
                        href={`/analysis/predictions?runId=${encodeURIComponent(selectedRun?.id || "")}`}
                      >
                        <Badge variant="default" className="font-mono hover:underline">
                          {rec.prediction_id}
                        </Badge>
                      </Link>
                    )}
                    {rec.anomaly_id && (
                      <Link
                        href={`/analysis/anomalies/${encodeURIComponent(rec.anomaly_id)}?runId=${encodeURIComponent(selectedRun?.id || "")}`}
                      >
                        <Badge variant="muted" className="font-mono hover:underline">
                          {rec.anomaly_id}
                        </Badge>
                      </Link>
                    )}
                  </div>
                </div>
              </CardHeader>

              <CardContent className="grid gap-4 pt-4 text-xs lg:grid-cols-12">
                <div className="space-y-3 lg:col-span-6">
                  <div>
                    <div className="text-[11px] font-semibold text-[var(--text-secondary)]">Justification</div>
                    <p className="mt-1 leading-relaxed text-[var(--text-primary)]">{rec.justification}</p>
                  </div>
                  <div>
                    <div className="text-[11px] font-semibold text-[var(--text-secondary)]">Expected Impact</div>
                    <p className="mt-1 text-[var(--text-secondary)]">{rec.expected_impact}</p>
                  </div>
                  {rec.supporting_log_ids.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[11px] text-[var(--text-muted)]">Evidence Logs:</span>
                      {rec.supporting_log_ids.slice(0, 6).map((lid) => (
                        <code
                          key={lid}
                          className="rounded bg-[var(--bg-muted)] px-1.5 py-0.5 font-mono text-[10px]"
                        >
                          {lid}
                        </code>
                      ))}
                    </div>
                  )}
                </div>

                <div className="space-y-3 lg:col-span-6">
                  {rec.preconditions.length > 0 && (
                    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--text-secondary)]">
                        <Wrench className="h-3 w-3" />
                        Preconditions
                      </div>
                      <ul className="mt-1.5 list-disc pl-4 space-y-1 text-[11px] text-[var(--text-primary)]">
                        {rec.preconditions.map((p, i) => (
                          <li key={i}>{p}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {rec.verification_steps.length > 0 && (
                    <div className="rounded-xl border border-[var(--status-success-border)] bg-[var(--status-success-bg)] p-3">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--status-success-fg)]">
                        <CheckCircle2 className="h-3 w-3" />
                        Verification Steps
                      </div>
                      <ul className="mt-1.5 list-disc pl-4 space-y-1 text-[11px] text-[var(--status-success-fg)]">
                        {rec.verification_steps.map((v, i) => (
                          <li key={i}>{v}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {rec.possible_risks.length > 0 && (
                    <div className="rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] p-3">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--status-warning-fg)]">
                        <ShieldAlert className="h-3 w-3" />
                        Possible Risks
                      </div>
                      <ul className="mt-1.5 list-disc pl-4 space-y-1 text-[11px] text-[var(--status-warning-fg)]">
                        {rec.possible_risks.map((r, i) => (
                          <li key={i}>{r}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

export default function RecommendationsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-[var(--text-muted)]">Loading recommendations...</div>}>
      <RecommendationsContent />
    </Suspense>
  );
}
