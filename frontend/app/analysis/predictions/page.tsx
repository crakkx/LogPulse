"use client";

import React, { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Activity, AlertTriangle, CheckCircle2, Clock, Info, TrendingUp } from "lucide-react";
import { api } from "@/lib/api";
import { CHART_AXIS_PROPS, CHART_GRID_PROPS, CHART_TOOLTIP_STYLE } from "@/lib/chart-theme";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge, riskVariant, statusVariant } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ChartCard, EmptyState, ErrorBanner, LoadingState, MetricCard, StatusIndicator } from "@/components/ui/primitives";
import type { PredictionsPayload } from "@/types";

function PredictionsContent() {
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [payload, setPayload] = useState<PredictionsPayload | null>(null);
  const [selectedPredId, setSelectedPredId] = useState<string>("");
  const [predLoading, setPredLoading] = useState(false);

  const loadPredictions = useCallback(async (runId: string) => {
    setPredLoading(true);
    try {
      const res = await api.listInvestigationPredictions(runId);
      setPayload(res);
      setSelectedPredId((prev) =>
        res.items.some((p) => p.prediction_id === prev) ? prev : res.items[0]?.prediction_id || ""
      );
    } catch {
      setPayload(null);
    } finally {
      setPredLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    api
      .listInvestigationPredictions(selectedRun.id)
      .then((res) => {
        if (cancelled) return;
        setPayload(res);
        setSelectedPredId((prev) =>
          res.items.some((p) => p.prediction_id === prev) ? prev : res.items[0]?.prediction_id || ""
        );
      })
      .catch(() => {
        if (!cancelled) setPayload(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun]);

  const activePrediction = useMemo(
    () => payload?.items.find((p) => p.prediction_id === selectedPredId) || payload?.items[0] || null,
    [payload, selectedPredId]
  );

  // Merge observed history and future forecast line cleanly without overlapping historical reality with predicted future
  const primaryForecast = useMemo(() => {
    if (!activePrediction?.forecast_metrics?.length) return null;
    return (
      activePrediction.forecast_metrics.find((m) => m.predicted_breach_timestamp) ||
      activePrediction.forecast_metrics[0]
    );
  }, [activePrediction]);

  const chartSeries = useMemo(() => {
    if (!primaryForecast) return [];
    const histPts = (primaryForecast.history_points || []).map((pt) => ({
      time: pt.timestamp.slice(11, 16) || pt.timestamp,
      observed: pt.value,
      forecast: null as number | null,
      threshold: primaryForecast.threshold_value,
    }));
    const futPts = (primaryForecast.forecast_points || []).map((pt) => ({
      time: `+${pt.horizon_minutes}m`,
      observed: null as number | null,
      forecast: pt.value,
      threshold: pt.threshold,
    }));
    if (histPts.length > 0 && futPts.length > 0) {
      // Anchor dashed forecast bridge cleanly from last observed point
      histPts[histPts.length - 1].forecast = histPts[histPts.length - 1].observed;
    }
    return [...histPts, ...futPts];
  }, [primaryForecast]);

  const elevatedCount = (payload?.items || []).filter(
    (p) =>
      (p.prediction_type === "forecast_threshold_breach" || p.prediction_type === "emerging_risk") &&
      (p.risk_level === "high" || p.risk_level === "medium")
  ).length;

  return (
    <div className="space-y-6">
      <AnalysisHeaderBar
        title="Predictions & Heuristic Risk"
        subtitle="Backtested time-series forecasting, threshold crossing detection, and leak-free replay evaluation."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          if (selectedRun) void loadPredictions(selectedRun.id);
        }}
      />

      <div className="flex items-start gap-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--kpi-lavender)] px-4 py-3 text-xs text-[var(--text-primary)]">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
        <span>
          <strong>Methodological Integrity:</strong> Risk scores (0–100) are{" "}
          <code className="font-mono">heuristic_risk</code> composites, never calibrated probabilities of failure.
          Ongoing threshold breaches already present at cutoff are separated from future threshold predictions.
        </span>
      </div>

      {error && <ErrorBanner message={error} />}

      {(loading || predLoading) && !payload ? (
        <LoadingState rows={3} />
      ) : !payload || (payload.items.length === 0 && payload.risk_assessments.length === 0) ? (
        <EmptyState
          icon={TrendingUp}
          title="No prediction results for this run"
          description="Run a Day 2 investigation or historical replay to generate time-series forecasts and risk assessments."
        />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              tone="blue"
              label="Elevated Future / Emerging Risks"
              value={elevatedCount}
              subtext={`${payload.items.length} total prediction item(s)`}
              icon={TrendingUp}
            />
            <MetricCard
              tone="lavender"
              label="Data Sufficiency"
              value={payload.prediction_run?.data_sufficiency_status || "unknown"}
              subtext={
                payload.prediction_run?.cutoff_timestamp
                  ? `Cutoff ${payload.prediction_run.cutoff_timestamp.slice(0, 19)}`
                  : "Full window span"
              }
              icon={Activity}
            />
            <MetricCard
              tone="blue"
              label="Selected Forecaster(s)"
              value={payload.prediction_run?.selected_model || "ewma_trend"}
              subtext="Selected via rolling-origin RMSE"
              icon={Clock}
            />
            <MetricCard
              tone="lavender"
              label="Supervised Predictor"
              value={payload.prediction_run?.supervised_status || "skipped"}
              subtext={payload.prediction_run?.supervised_reason?.slice(0, 60) || "Insufficient episodes"}
              icon={AlertTriangle}
            />
          </div>

          <div className="grid gap-6 lg:grid-cols-12">
            {/* Risk & Prediction Selector */}
            <Card className="lg:col-span-5">
              <CardHeader>
                <CardTitle>Service Predictions & Risk Scores</CardTitle>
                <CardDescription>Click an entry to inspect forecast chart and evidence</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {payload.items.map((p) => (
                  <button
                    key={p.prediction_id}
                    type="button"
                    onClick={() => setSelectedPredId(p.prediction_id)}
                    className={`w-full rounded-xl border p-3.5 text-left text-xs transition-colors cursor-pointer ${
                      activePrediction?.prediction_id === p.prediction_id
                        ? "border-[var(--accent-primary)] bg-[var(--kpi-blue)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:bg-[var(--bg-muted)]"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono font-semibold">{p.prediction_id}</span>
                      <div className="flex items-center gap-1.5">
                        <Badge variant={riskVariant(p.risk_level)}>
                          {p.risk_level} ({p.risk_score}/100)
                        </Badge>
                        <StatusIndicator status={p.validation_status} />
                      </div>
                    </div>
                    <div className="mt-1.5 font-medium text-[var(--text-primary)]">{p.predicted_issue}</div>
                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-secondary)]">
                      <span>{p.affected_service} · {p.prediction_type}</span>
                      <span className="tabular-nums">
                        {p.model_used} · {p.forecast_horizon_minutes}m
                      </span>
                    </div>
                  </button>
                ))}

                {/* Supervised status / overall limitations */}
                {payload.prediction_run?.supervised_reason && (
                  <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-[11px] text-[var(--text-secondary)]">
                    <div className="font-semibold text-[var(--text-primary)]">Supervised ML Status</div>
                    <p className="mt-1">{payload.prediction_run.supervised_reason}</p>
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Forecast Visualization & Details */}
            {activePrediction && (
              <div className="space-y-6 lg:col-span-7">
                <ChartCard
                  title={
                    primaryForecast
                      ? `${primaryForecast.service} · ${primaryForecast.metric_name}`
                      : `${activePrediction.affected_service} Forecast`
                  }
                  description={
                    primaryForecast
                      ? `Observed history (solid) vs ${primaryForecast.model_name} forecast (dashed) · MAE=${primaryForecast.backtest_mae} · RMSE=${primaryForecast.backtest_rmse}`
                      : "No multi-window time-series forecast available"
                  }
                  contentClassName="h-72"
                >
                  {chartSeries.length > 0 ? (
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={chartSeries} margin={{ top: 10, right: 16, left: -8, bottom: 0 }}>
                        <CartesianGrid {...CHART_GRID_PROPS} />
                        <XAxis dataKey="time" {...CHART_AXIS_PROPS} />
                        <YAxis {...CHART_AXIS_PROPS} />
                        <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                        {primaryForecast?.threshold_value !== null && primaryForecast?.threshold_value !== undefined && (
                          <ReferenceLine
                            y={primaryForecast.threshold_value}
                            stroke="#dc2626"
                            strokeDasharray="3 3"
                            label={{ value: `Threshold (${primaryForecast.threshold_value})`, fill: "#dc2626", fontSize: 10 }}
                          />
                        )}
                        <Line
                          type="monotone"
                          dataKey="observed"
                          name="Observed"
                          stroke="var(--chart-1)"
                          strokeWidth={2}
                          dot={{ r: 2 }}
                          connectNulls={false}
                        />
                        <Line
                          type="monotone"
                          dataKey="forecast"
                          name="Projected Forecast"
                          stroke="var(--chart-2)"
                          strokeDasharray="5 4"
                          strokeWidth={2.25}
                          dot={{ r: 3 }}
                          connectNulls={false}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  ) : (
                    <div className="flex h-full items-center justify-center text-xs text-[var(--text-muted)]">
                      Forecast chart unavailable for abstained assessment.
                    </div>
                  )}
                </ChartCard>

                <Card>
                  <CardHeader>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <CardTitle>Rationale, Precursors & Risk Breakdown</CardTitle>
                      <Badge variant={statusVariant(activePrediction.validation_status)}>
                        {activePrediction.validation_status}
                      </Badge>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-4 text-xs">
                    <p className="text-[var(--text-primary)] leading-relaxed">
                      {activePrediction.confidence_rationale}
                    </p>

                    {/* Replay verification outcome if replay ran */}
                    {activePrediction.replay_actual_outcome && (
                      <div className="rounded-xl border border-[var(--status-info-border)] bg-[var(--status-info-bg)] p-3.5 text-[var(--status-info-fg)]">
                        <div className="flex items-center gap-1.5 font-semibold">
                          <CheckCircle2 className="h-4 w-4" />
                          Post-Cutoff Replay Outcome (Revealed After Prediction)
                        </div>
                        <div className="mt-1.5 text-[11px] tabular-nums">
                          Subsequent Faults Observed: <strong>{activePrediction.replay_actual_outcome.post_cutoff_fault_count}</strong> ·
                          Lead Time:{" "}
                          <strong>
                            {activePrediction.replay_actual_outcome.actual_lead_time_minutes !== null
                              ? `${activePrediction.replay_actual_outcome.actual_lead_time_minutes} min`
                              : "N/A"}
                          </strong>{" "}
                          · First Subsequent Fault:{" "}
                          {activePrediction.replay_actual_outcome.first_subsequent_fault_timestamp || "None"}
                        </div>
                      </div>
                    )}

                    {/* Component Risk Bars */}
                    {(() => {
                      const ra = payload.risk_assessments.find(
                        (r) => r.service === activePrediction.affected_service
                      );
                      if (!ra || !Object.keys(ra.component_scores || {}).length) return null;
                      return (
                        <div className="space-y-2">
                          <div className="text-[11px] font-semibold text-[var(--text-secondary)]">
                            Heuristic Risk Pillars ({ra.composite_risk_score}/100)
                          </div>
                          {Object.entries(ra.component_scores).map(([k, val]) => (
                            <div key={k} className="flex items-center gap-3 text-[11px]">
                              <span className="w-48 truncate text-[var(--text-secondary)]">{k}</span>
                              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--bg-muted)]">
                                <div
                                  className="h-full rounded-full bg-[var(--chart-2)]"
                                  style={{ width: `${Math.min(100, val)}%` }}
                                />
                              </div>
                              <span className="w-10 text-right tabular-nums">{val.toFixed(0)}</span>
                            </div>
                          ))}
                        </div>
                      );
                    })()}

                    {activePrediction.precursor_signals.length > 0 && (
                      <div className="space-y-1.5">
                        <div className="text-[11px] font-semibold text-[var(--text-secondary)]">
                          Precursor Patterns Prior to Cutoff
                        </div>
                        {activePrediction.precursor_signals.map((sig, i) => (
                          <div
                            key={i}
                            className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-[11px]"
                          >
                            <span className="font-semibold">{sig.signal_type}:</span> {sig.description}
                          </div>
                        ))}
                      </div>
                    )}

                    {activePrediction.supporting_log_ids.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 pt-1 text-[11px]">
                        <span className="text-[var(--text-muted)]">Supporting Logs:</span>
                        {activePrediction.supporting_log_ids.slice(0, 6).map((lid) => (
                          <code key={lid} className="rounded bg-[var(--bg-muted)] px-1.5 py-0.5 font-mono text-[10px]">
                            {lid}
                          </code>
                        ))}
                        <Link
                          href={`/analysis/recommendations?runId=${encodeURIComponent(selectedRun?.id || "")}`}
                          className="ml-auto text-[var(--accent-link)] hover:underline"
                        >
                          View Recommendations →
                        </Link>
                      </div>
                    )}
                  </CardContent>
                </Card>
              </div>
            )}
          </div>
        </>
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
