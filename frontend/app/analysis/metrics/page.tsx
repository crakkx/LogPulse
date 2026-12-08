"use client";

import React, { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Cpu, Gauge } from "lucide-react";
import { api } from "@/lib/api";
import { CHART_AXIS_PROPS, CHART_GRID_PROPS, CHART_TOOLTIP_STYLE } from "@/lib/chart-theme";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import {
  ChartCard,
  DataTable,
  EmptyState,
  ErrorBanner,
  LoadingState,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";
import type { BaselineItem, FeatureWindowRow, MetricFeatureDefinition } from "@/types";

function MetricIntelligenceContent() {
  const { runs, selectedRun, error, reload, selectRun } = useSelectedAnalysisRun();
  const [featureDefs, setFeatureDefs] = useState<MetricFeatureDefinition[]>([]);
  const [windowRows, setWindowRows] = useState<FeatureWindowRow[]>([]);
  const [baselines, setBaselines] = useState<BaselineItem[]>([]);
  const [detRuns, setDetRuns] = useState<
    Array<{
      detector_type: string;
      service: string;
      window_seconds: number;
      windows_evaluated: number;
      anomalies_flagged: number;
    }>
  >([]);
  const [models, setModels] = useState<
    Array<{
      service: string;
      detector_type: string;
      feature_names: string[];
      training_window_count: number;
      random_seed: number;
      threshold: number;
    }>
  >([]);
  const [selectedService, setSelectedService] = useState("");
  const [selectedWinSec, setSelectedWinSec] = useState<number | undefined>(undefined);

  const applyMetricsResponse = useCallback(
    (
      featRes: Awaited<ReturnType<typeof api.getAnalysisFeatures>>,
      baseRes: Awaited<ReturnType<typeof api.getAnalysisBaselines>>,
      metRes: Awaited<ReturnType<typeof api.getAnalysisMetrics>>
    ) => {
      setFeatureDefs(featRes.feature_definitions);
      setWindowRows(featRes.window_rows);
      setBaselines(baseRes.items);
      setDetRuns(metRes.detector_runs);
      setModels(metRes.trained_models);
      if (featRes.window_rows.length > 0) {
        const svcs = Array.from(new Set(featRes.window_rows.map((r) => r.service))).sort();
        const wins = Array.from(
          new Set(featRes.window_rows.map((r) => r.window_seconds))
        ).sort((a, b) => a - b);
        setSelectedService((prev) => (prev && svcs.includes(prev) ? prev : svcs[0]));
        setSelectedWinSec((prev) => (prev && wins.includes(prev) ? prev : wins[0]));
      }
    },
    []
  );

  const loadMetricsData = useCallback(async () => {
    if (!selectedRun) return;
    try {
      const [featRes, baseRes, metRes] = await Promise.all([
        api.getAnalysisFeatures(selectedRun.id, { limit: 400 }),
        api.getAnalysisBaselines(selectedRun.id),
        api.getAnalysisMetrics(selectedRun.id),
      ]);
      applyMetricsResponse(featRes, baseRes, metRes);
    } catch {
      // ignore if incomplete run
    }
  }, [selectedRun, applyMetricsResponse]);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    Promise.all([
      api.getAnalysisFeatures(selectedRun.id, { limit: 400 }),
      api.getAnalysisBaselines(selectedRun.id),
      api.getAnalysisMetrics(selectedRun.id),
    ])
      .then(([featRes, baseRes, metRes]) => {
        if (!cancelled) applyMetricsResponse(featRes, baseRes, metRes);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [selectedRun, applyMetricsResponse]);

  const services = useMemo(
    () => Array.from(new Set(windowRows.map((r) => r.service))).sort(),
    [windowRows]
  );
  const windowSizes = useMemo(
    () => Array.from(new Set(windowRows.map((r) => r.window_seconds))).sort((a, b) => a - b),
    [windowRows]
  );

  const chartData = useMemo(
    () =>
      windowRows
        .filter(
          (r) =>
            (!selectedService || r.service === selectedService) &&
            (selectedWinSec === undefined || r.window_seconds === selectedWinSec)
        )
        .sort((a, b) => a.window_start_epoch - b.window_start_epoch)
        .map((r) => ({
          time: r.window_start.slice(11, 19),
          error_rate: r.error_rate,
          http_5xx_rate: r.http_5xx_rate,
          latency_p95_ms: r.latency_p95_ms,
          log_count: r.log_count,
          in_ref: r.in_reference_split,
        })),
    [windowRows, selectedService, selectedWinSec]
  );

  return (
    <div className="space-y-6">
      <AnalysisHeaderBar
        title="Metric Intelligence"
        subtitle="Agent-selected numerical features, null-safe window aggregations, chronological baselines, and Isolation Forest models."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          void loadMetricsData();
        }}
      />

      {error && <ErrorBanner message={error} />}

      {/* Selected Features Table */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Gauge className="h-4 w-4 text-[var(--text-secondary)]" />
            Selected Feature Plan ({featureDefs.length})
          </CardTitle>
          <CardDescription>
            Identifiers, ground-truth labels, and static allocation capacity fields are excluded automatically.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {featureDefs.length === 0 ? (
            <EmptyState
              title="No feature plan recorded"
              description="Metric Intelligence may have been skipped if the dataset lacked valid timestamps."
            />
          ) : (
            <DataTable>
              <TableHeader>
                <TableRow>
                  <TableHead>Feature</TableHead>
                  <TableHead>Source Column</TableHead>
                  <TableHead>Aggregation</TableHead>
                  <TableHead>Availability</TableHead>
                  <TableHead>Selection Rationale</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {featureDefs.map((fd) => (
                  <TableRow key={fd.feature_name}>
                    <TableCell className="font-mono font-medium">{fd.feature_name}</TableCell>
                    <TableCell className="font-mono text-[var(--text-secondary)]">
                      {fd.source_field}
                    </TableCell>
                    <TableCell>
                      {fd.aggregation}
                      {fd.unit ? ` (${fd.unit})` : ""}
                    </TableCell>
                    <TableCell className="tabular-nums">
                      {fd.availability_pct.toFixed(1)}%
                    </TableCell>
                    <TableCell className="text-[var(--text-secondary)]">{fd.rationale}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </DataTable>
          )}
        </CardContent>
      </Card>

      {/* Window Time-Series Charts */}
      <ChartCard
        title="Window Time-Series"
        description="Line gaps reflect genuinely unavailable HTTP/latency telemetry (never zero-filled)"
        actions={
          <div className="flex gap-2">
            <Select value={selectedService} onChange={(e) => setSelectedService(e.target.value)}>
              {services.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </Select>
            <Select
              value={selectedWinSec ?? ""}
              onChange={(e) => setSelectedWinSec(Number(e.target.value))}
            >
              {windowSizes.map((w) => (
                <option key={w} value={w}>
                  {w}s windows
                </option>
              ))}
            </Select>
          </div>
        }
      >
        {chartData.length === 0 ? (
          <div className="py-10 text-center text-xs text-[var(--text-muted)]">
            No timestamped time windows available for this selection.
          </div>
        ) : (
          <div className="grid gap-6 lg:grid-cols-2">
            <div className="h-64 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
              <div className="mb-2 text-xs font-medium text-[var(--text-secondary)]">
                Error Rate & HTTP 5xx Rate
              </div>
              <ResponsiveContainer width="100%" height="90%">
                <LineChart data={chartData}>
                  <CartesianGrid {...CHART_GRID_PROPS} />
                  <XAxis dataKey="time" {...CHART_AXIS_PROPS} />
                  <YAxis {...CHART_AXIS_PROPS} />
                  <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                  <Line
                    type="linear"
                    dataKey="error_rate"
                    name="Error Rate"
                    stroke="#ef4444"
                    strokeWidth={1.75}
                    dot={false}
                    connectNulls={false}
                  />
                  <Line
                    type="linear"
                    dataKey="http_5xx_rate"
                    name="HTTP 5xx Rate"
                    stroke="var(--chart-2)"
                    strokeWidth={1.75}
                    dot={false}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>

            <div className="h-64 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
              <div className="mb-2 text-xs font-medium text-[var(--text-secondary)]">
                P95 Latency (ms) & Log Volume
              </div>
              <ResponsiveContainer width="100%" height="90%">
                <LineChart data={chartData}>
                  <CartesianGrid {...CHART_GRID_PROPS} />
                  <XAxis dataKey="time" {...CHART_AXIS_PROPS} />
                  <YAxis {...CHART_AXIS_PROPS} />
                  <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                  <Line
                    type="linear"
                    dataKey="latency_p95_ms"
                    name="Latency P95 (ms)"
                    stroke="var(--chart-1)"
                    strokeWidth={1.75}
                    dot={false}
                    connectNulls={false}
                  />
                  <Line
                    type="linear"
                    dataKey="log_count"
                    name="Log Count"
                    stroke="var(--chart-5)"
                    strokeDasharray="4 4"
                    strokeWidth={1.5}
                    dot={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>
        )}
      </ChartCard>

      {/* Baselines & ML Models */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Chronological Baselines ({baselines.length})</CardTitle>
            <CardDescription>Computed strictly from earlier reference windows</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2.5">
            {baselines.map((b) => (
              <div
                key={b.id}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">
                    {b.service} ({b.window_seconds}s)
                  </span>
                  <Badge variant={b.reference_type === "insufficient" ? "warning" : "default"}>
                    {b.reference_type} · {b.window_count} windows
                  </Badge>
                </div>
                <div className="mt-1 text-[11px] tabular-nums text-[var(--text-muted)]">
                  {b.reference_period_start || "—"} → {b.reference_period_end || "—"}
                </div>
                {b.limitations.length > 0 && (
                  <div className="mt-1.5 text-[11px] text-[var(--status-warning-fg)]">
                    {b.limitations.join("; ")}
                  </div>
                )}
              </div>
            ))}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Cpu className="h-4 w-4 text-[var(--text-secondary)]" />
              Trained Detectors & Model State
            </CardTitle>
            <CardDescription>Deterministic ML artifacts saved alongside evaluation summaries</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {models.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[var(--border-subtle)] p-4 text-[var(--text-muted)]">
                Isolation Forest skipped (requires at least 8 reference windows and 2 valid features).
              </div>
            ) : (
              models.map((m, i) => (
                <div
                  key={`${m.service}-${i}`}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">
                      {m.service} — {m.detector_type}
                    </span>
                    <Badge variant="muted">seed={m.random_seed}</Badge>
                  </div>
                  <div className="mt-1 text-[11px] text-[var(--text-secondary)] tabular-nums">
                    {m.training_window_count} training windows · threshold={m.threshold}
                  </div>
                  <div className="mt-1 font-mono text-[10px] text-[var(--text-muted)]">
                    {m.feature_names.join(", ")}
                  </div>
                </div>
              ))
            )}
            {detRuns.map((dr, i) => (
              <div
                key={i}
                className="flex items-center justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-[11px]"
              >
                <span className="font-mono font-medium">
                  {dr.detector_type} ({dr.service})
                </span>
                <span className="tabular-nums text-[var(--text-secondary)]">
                  {dr.windows_evaluated} windows · <strong>{dr.anomalies_flagged}</strong> flagged
                </span>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export default function MetricIntelligencePage() {
  return (
    <Suspense fallback={<LoadingState rows={3} />}>
      <MetricIntelligenceContent />
    </Suspense>
  );
}
