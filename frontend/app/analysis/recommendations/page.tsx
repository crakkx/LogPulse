"use client";

import React, { Suspense, useEffect, useState } from "react";
import { Lightbulb, ArrowRight, Shield, Server } from "lucide-react";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner } from "@/components/ui/primitives";

type Recommendation = {
  id: string;
  action_title: string;
  action_description: string;
  action_type: string;
  priority: string;
  target_service: string | null;
  rationale: string;
  expected_impact: string;
  confidence: number;
  evidence_refs: string[];
  prediction_id: string | null;
};

function priorityColor(p: string) {
  if (p === "critical") return "bg-rose-500/15 text-rose-600 border-rose-500/30";
  if (p === "high") return "bg-orange-500/15 text-orange-600 border-orange-500/30";
  if (p === "medium") return "bg-amber-500/15 text-amber-600 border-amber-500/30";
  return "bg-slate-400/15 text-slate-500 border-slate-400/30";
}

function actionTypeIcon(type: string) {
  if (type === "restart") return "↺";
  if (type === "scale") return "⇑";
  if (type === "rollback") return "↩";
  if (type === "alert") return "⚠";
  if (type === "config_change") return "⚙";
  return "⌕";
}

function RecommendationsContent() {
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [recs, setRecs] = useState<Recommendation[]>([]);
  const [fetching, setFetching] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedRun) return;
    setFetching(true);
    setFetchError(null);
    fetch(`${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"}/api/v1/analysis/runs/${selectedRun.id}/recommendations`)
      .then((r) => r.json())
      .then((d) => setRecs(d.recommendations || []))
      .catch((e) => setFetchError(String(e)))
      .finally(() => setFetching(false));
  }, [selectedRun]);

  return (
    <div>
      <AnalysisHeaderBar
        title="Recommendations"
        subtitle="AI-generated actionable remediation steps with evidence chains and expected impact."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => { void reload(); }}
      />

      {(error || fetchError) && <ErrorBanner message={error || fetchError || ""} />}

      {!loading && !selectedRun ? (
        <EmptyState title="No analysis run selected" description="Start an analysis run to see recommendations." />
      ) : fetching ? (
        <div className="py-12 text-center text-xs text-[var(--text-muted)]">Loading recommendations...</div>
      ) : recs.length === 0 ? (
        <EmptyState
          title="No recommendations yet"
          description="Recommendations appear after the Day 2 Recommendation Agent completes."
        />
      ) : (
        <div className="space-y-4">
          <div className="grid grid-cols-3 gap-4">
            <Card><CardContent className="pt-4"><div className="text-2xl font-bold">{recs.length}</div><div className="text-xs text-[var(--text-secondary)]">Total Recommendations</div></CardContent></Card>
            <Card><CardContent className="pt-4"><div className="text-2xl font-bold text-rose-600">{recs.filter((r) => r.priority === "critical" || r.priority === "high").length}</div><div className="text-xs text-[var(--text-secondary)]">High Priority</div></CardContent></Card>
            <Card><CardContent className="pt-4"><div className="text-2xl font-bold">{[...new Set(recs.map((r) => r.target_service).filter(Boolean))].length}</div><div className="text-xs text-[var(--text-secondary)]">Target Services</div></CardContent></Card>
          </div>

          <div className="space-y-3">
            {recs.map((rec) => (
              <Card key={rec.id} className="overflow-hidden">
                <CardHeader>
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="shrink-0 flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--bg-muted)] text-sm font-bold text-[var(--accent-primary)]">
                        {actionTypeIcon(rec.action_type)}
                      </span>
                      <CardTitle className="text-sm">{rec.action_title}</CardTitle>
                    </div>
                    <span className={`shrink-0 inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-semibold ${priorityColor(rec.priority)}`}>
                      {rec.priority.toUpperCase()}
                    </span>
                  </div>
                  <CardDescription className="mt-1 flex flex-wrap gap-3 text-[11px]">
                    <span className="capitalize">{rec.action_type.replace("_", " ")}</span>
                    {rec.target_service && (
                      <span className="flex items-center gap-1"><Server className="h-3 w-3" />{rec.target_service}</span>
                    )}
                    <span className="flex items-center gap-1"><Shield className="h-3 w-3" />Confidence: {(rec.confidence * 100).toFixed(0)}%</span>
                  </CardDescription>
                </CardHeader>
                <CardContent className="border-t border-[var(--border-subtle)] pt-4 space-y-3">
                  <p className="text-xs text-[var(--text-primary)]">{rec.action_description}</p>

                  {rec.rationale && (
                    <div className="rounded-lg bg-[var(--bg-surface)] border border-[var(--border-subtle)] p-3 text-xs">
                      <div className="text-[11px] font-semibold text-[var(--text-secondary)] mb-1">Why this action</div>
                      <p className="text-[var(--text-secondary)]">{rec.rationale}</p>
                    </div>
                  )}

                  {rec.expected_impact && (
                    <div className="flex items-start gap-2 text-xs text-[var(--text-secondary)]">
                      <ArrowRight className="mt-0.5 h-3 w-3 shrink-0 text-emerald-600" />
                      <span><span className="font-medium text-emerald-700">Expected impact: </span>{rec.expected_impact}</span>
                    </div>
                  )}

                  {rec.evidence_refs.length > 0 && (
                    <div className="text-[11px] text-[var(--text-muted)]">
                      Supported by {rec.evidence_refs.length} anomaly evidence ref{rec.evidence_refs.length !== 1 ? "s" : ""}
                    </div>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>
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
