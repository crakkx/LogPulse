"use client";

import React, { Suspense, useEffect, useState } from "react";
import { TrendingUp, AlertTriangle, Clock, Target } from "lucide-react";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner } from "@/components/ui/primitives";

type IncidentPrediction = {
  id: string;
  title: string;
  risk_level: string;
  risk_score: number;
  affected_services: string[];
  prediction_basis: string[];
  time_to_failure_estimate: string | null;
  confidence: number;
  trend_direction: string;
  evidence_summary: string;
  supporting_anomaly_ids: string[];
};

function riskColor(level: string) {
  if (level === "critical") return "bg-rose-500/15 text-rose-600 border-rose-500/30";
  if (level === "high") return "bg-orange-500/15 text-orange-600 border-orange-500/30";
  if (level === "medium") return "bg-amber-500/15 text-amber-600 border-amber-500/30";
  return "bg-slate-400/15 text-slate-500 border-slate-400/30";
}

function trendIcon(trend: string) {
  if (trend === "degrading") return "↘ Degrading";
  if (trend === "spiking") return "↑ Spiking";
  if (trend === "increasing") return "↗ Increasing";
  return "→ Stable";
}

function PredictionsContent() {
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [predictions, setPredictions] = useState<IncidentPrediction[]>([]);
  const [fetching, setFetching] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedRun) return;
    setFetching(true);
    setFetchError(null);
    fetch(`${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"}/api/v1/analysis/runs/${selectedRun.id}/predictions`)
      .then((r) => r.json())
      .then((d) => setPredictions(d.predictions || []))
      .catch((e) => setFetchError(String(e)))
      .finally(() => setFetching(false));
  }, [selectedRun]);

  const critical = predictions.filter((p) => p.risk_level === "critical").length;
  const high = predictions.filter((p) => p.risk_level === "high").length;

  return (
    <div>
      <AnalysisHeaderBar
        title="Incident Predictions"
        subtitle="ML/AI-powered risk scoring, time-to-failure estimates, and trend analysis from verified anomalies."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => { void reload(); }}
      />

      {(error || fetchError) && <ErrorBanner message={error || fetchError || ""} />}

      {!loading && !selectedRun ? (
        <EmptyState title="No analysis run selected" description="Start an analysis run to see incident predictions." />
      ) : fetching ? (
        <div className="py-12 text-center text-xs text-[var(--text-muted)]">Loading predictions...</div>
      ) : predictions.length === 0 ? (
        <EmptyState
          title="No predictions yet"
          description="Predictions appear after the Day 2 Prediction Agent completes. Ensure a full analysis run is done."
        />
      ) : (
        <div className="space-y-4">
          <div className="grid grid-cols-4 gap-4">
            <Card><CardContent className="pt-4"><div className="text-2xl font-bold">{predictions.length}</div><div className="text-xs text-[var(--text-secondary)]">Total Predictions</div></CardContent></Card>
            <Card><CardContent className="pt-4"><div className="text-2xl font-bold text-rose-600">{critical}</div><div className="text-xs text-[var(--text-secondary)]">Critical Risk</div></CardContent></Card>
            <Card><CardContent className="pt-4"><div className="text-2xl font-bold text-orange-600">{high}</div><div className="text-xs text-[var(--text-secondary)]">High Risk</div></CardContent></Card>
            <Card><CardContent className="pt-4"><div className="text-2xl font-bold">{predictions.filter((p) => p.time_to_failure_estimate).length}</div><div className="text-xs text-[var(--text-secondary)]">With TTF Estimate</div></CardContent></Card>
          </div>

          <div className="space-y-3">
            {predictions.map((pred) => (
              <Card key={pred.id} className="overflow-hidden">
                <CardHeader>
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-2 min-w-0">
                      <AlertTriangle className="h-4 w-4 shrink-0 text-[var(--accent-primary)]" />
                      <CardTitle className="text-sm">{pred.title}</CardTitle>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className={`inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-semibold ${riskColor(pred.risk_level)}`}>
                        {pred.risk_level.toUpperCase()}
                      </span>
                    </div>
                  </div>
                  <CardDescription className="mt-1 flex flex-wrap gap-3 text-[11px]">
                    <span className="flex items-center gap-1"><TrendingUp className="h-3 w-3" />{trendIcon(pred.trend_direction)}</span>
                    <span className="flex items-center gap-1"><Target className="h-3 w-3" />Score: {(pred.risk_score * 100).toFixed(0)}%</span>
                    <span>Confidence: {(pred.confidence * 100).toFixed(0)}%</span>
                    {pred.time_to_failure_estimate && (
                      <span className="flex items-center gap-1 font-medium text-rose-600">
                        <Clock className="h-3 w-3" />TTF: {pred.time_to_failure_estimate}
                      </span>
                    )}
                  </CardDescription>
                </CardHeader>
                <CardContent className="border-t border-[var(--border-subtle)] pt-4 space-y-3">
                  <p className="text-xs text-[var(--text-secondary)]">{pred.evidence_summary}</p>

                  <div className="flex flex-wrap gap-1.5">
                    {pred.affected_services.map((svc) => (
                      <span key={svc} className="rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)]">{svc}</span>
                    ))}
                  </div>

                  {pred.prediction_basis.length > 0 && (
                    <details className="text-xs">
                      <summary className="cursor-pointer font-medium text-[var(--text-secondary)]">Prediction basis ({pred.prediction_basis.length} signals)</summary>
                      <ul className="mt-2 space-y-1 text-[11px] text-[var(--text-muted)]">
                        {pred.prediction_basis.map((b, i) => <li key={i} className="flex items-start gap-1"><span>•</span>{b}</li>)}
                      </ul>
                    </details>
                  )}

                  <div className="h-2 overflow-hidden rounded-full bg-[var(--bg-muted)]">
                    <div
                      className={`h-full rounded-full transition-all ${pred.risk_level === "critical" ? "bg-rose-500" : pred.risk_level === "high" ? "bg-orange-500" : pred.risk_level === "medium" ? "bg-amber-500" : "bg-slate-400"}`}
                      style={{ width: `${pred.risk_score * 100}%` }}
                    />
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export default function PredictionsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-[var(--text-muted)]">Loading predictions...</div>}>
      <PredictionsContent />
    </Suspense>
  );
}
