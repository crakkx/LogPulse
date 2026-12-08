"use client";

import React, { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, ExternalLink, Filter, Server, ShieldCheck } from "lucide-react";
import { api } from "@/lib/api";
import {
  CHART_AXIS_PROPS,
  CHART_GRID_PROPS,
  CHART_TOOLTIP_STYLE,
  SEMANTIC_SEVERITY_COLORS,
} from "@/lib/chart-theme";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge, severityVariant, statusVariant } from "@/components/ui/badge";
import { Select } from "@/components/ui/input";
import {
  ChartCard,
  DataTable,
  EmptyState,
  ErrorBanner,
  FilterBar,
  LoadingState,
  MetricCard,
  StatusIndicator,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { AnomalyItem } from "@/types";

function AnomalyDashboardContent() {
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [anomalies, setAnomalies] = useState<AnomalyItem[]>([]);
  const [total, setTotal] = useState(0);

  const [serviceFilter, setServiceFilter] = useState("");
  const [severityFilter, setSeverityFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [detectorFilter, setDetectorFilter] = useState("");

  const loadAnomalies = useCallback(async () => {
    if (!selectedRun) return;
    try {
      const res = await api.listAnalysisAnomalies(selectedRun.id, {
        service: serviceFilter || undefined,
        severity: severityFilter || undefined,
        validation_status: statusFilter || undefined,
        detector: detectorFilter || undefined,
        page_size: 200,
      });
      setAnomalies(res.items);
      setTotal(res.total);
    } catch {
      setAnomalies([]);
      setTotal(0);
    }
  }, [selectedRun, serviceFilter, severityFilter, statusFilter, detectorFilter]);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    api
      .listAnalysisAnomalies(selectedRun.id, {
        service: serviceFilter || undefined,
        severity: severityFilter || undefined,
        validation_status: statusFilter || undefined,
        detector: detectorFilter || undefined,
        page_size: 200,
      })
      .then((res) => {
        if (!cancelled) {
          setAnomalies(res.items);
          setTotal(res.total);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAnomalies([]);
          setTotal(0);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun, serviceFilter, severityFilter, statusFilter, detectorFilter]);

  const servicesList = useMemo(
    () => Array.from(new Set(anomalies.map((a) => a.affected_service))).sort(),
    [anomalies]
  );
  const detectorsList = useMemo(
    () => Array.from(new Set(anomalies.flatMap((a) => a.detected_by))).sort(),
    [anomalies]
  );

  const byServiceData = useMemo(() => {
    const counts: Record<string, { service: string; count: number; maxScore: number }> = {};
    for (const a of anomalies) {
      if (!counts[a.affected_service]) {
        counts[a.affected_service] = { service: a.affected_service, count: 0, maxScore: 0 };
      }
      counts[a.affected_service].count += 1;
      counts[a.affected_service].maxScore = Math.max(
        counts[a.affected_service].maxScore,
        a.anomaly_score
      );
    }
    return Object.values(counts).sort((a, b) => b.count - a.count);
  }, [anomalies]);

  const bySeverityData = useMemo(() => {
    const counts: Record<string, number> = { critical: 0, high: 0, medium: 0, low: 0 };
    for (const a of anomalies) {
      counts[a.severity] = (counts[a.severity] || 0) + 1;
    }
    return Object.entries(counts).map(([severity, count]) => ({ severity, count }));
  }, [anomalies]);

  const timelineData = useMemo(
    () =>
      anomalies
        .filter((a) => a.window_start)
        .map((a) => ({
          time: (a.window_start || "").slice(11, 19) || a.window_start || "",
          score: a.anomaly_score,
          id: a.anomaly_id,
          severity: a.severity,
        }))
        .slice(0, 30),
    [anomalies]
  );

  const verifiedCount = anomalies.filter((a) => a.validation_status === "verified").length;
  const criticalHighCount = anomalies.filter(
    (a) => a.severity === "critical" || a.severity === "high"
  ).length;

  return (
    <div>
      <AnalysisHeaderBar
        title="Anomalies"
        subtitle="Ranked evidence-backed anomalies and early warning signals (score indicates intensity 0–100, not failure probability)."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          void loadAnomalies();
        }}
      />

      {error && <ErrorBanner message={error} />}

      {loading ? (
        <LoadingState rows={3} />
      ) : (
        <div className="space-y-6">
          {/* 4 SnowUI KPI Cards */}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              tone="blue"
              label="Total Signals"
              value={total}
              subtext={`${verifiedCount} verified · ${total - verifiedCount} unverified`}
              icon={ShieldCheck}
            />
            <MetricCard
              tone="lavender"
              label="Critical & High"
              value={criticalHighCount}
              subtext="Priority Day 1 findings"
              icon={AlertTriangle}
            />
            <MetricCard
              tone="blue"
              label="Affected Services"
              value={byServiceData.length}
              subtext="Isolated per service (no Day 2 RCA)"
              icon={Server}
            />
            <MetricCard
              tone="lavender"
              label="Early Warnings"
              value={anomalies.filter((a) => a.early_warning_signal).length}
              subtext="Verified pre-incident indicators"
              icon={AlertTriangle}
            />
          </div>

          {/* 3-Column Restrained Charts */}
          <div className="grid gap-6 lg:grid-cols-3">
            <ChartCard
              title="Affected Services"
              description="Signal counts per service"
              contentClassName="h-56"
            >
              {byServiceData.length === 0 ? (
                <div className="flex h-full items-center justify-center text-xs text-[var(--text-muted)]">
                  No anomaly data
                </div>
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={byServiceData}>
                    <CartesianGrid {...CHART_GRID_PROPS} />
                    <XAxis dataKey="service" {...CHART_AXIS_PROPS} interval={0} fontSize={10} />
                    <YAxis {...CHART_AXIS_PROPS} />
                    <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                    <Bar dataKey="count" name="Findings" fill="var(--chart-2)" radius={[6, 6, 0, 0]} barSize={24} />
                  </BarChart>
                </ResponsiveContainer>
              )}
            </ChartCard>

            <ChartCard
              title="Severity Distribution"
              description="Normalized risk levels"
              contentClassName="h-56"
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={bySeverityData}>
                  <CartesianGrid {...CHART_GRID_PROPS} />
                  <XAxis dataKey="severity" {...CHART_AXIS_PROPS} />
                  <YAxis {...CHART_AXIS_PROPS} />
                  <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                  <Bar dataKey="count" name="Findings" radius={[6, 6, 0, 0]} barSize={26}>
                    {bySeverityData.map((entry) => (
                      <Cell
                        key={entry.severity}
                        fill={SEMANTIC_SEVERITY_COLORS[entry.severity] || "var(--chart-2)"}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Window Intensity Timeline"
              description="Observed anomaly scores (0–100)"
              contentClassName="h-56"
            >
              {timelineData.length === 0 ? (
                <div className="flex h-full items-center justify-center text-xs text-[var(--text-muted)]">
                  No timestamped windows
                </div>
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={timelineData}>
                    <CartesianGrid {...CHART_GRID_PROPS} />
                    <XAxis dataKey="time" {...CHART_AXIS_PROPS} />
                    <YAxis domain={[0, 100]} {...CHART_AXIS_PROPS} />
                    <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                    <Bar dataKey="score" name="Intensity" fill="var(--chart-1)" radius={[4, 4, 0, 0]} barSize={16} />
                  </BarChart>
                </ResponsiveContainer>
              )}
            </ChartCard>
          </div>

          {/* Filter Bar & Table */}
          <Card>
            <CardHeader className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
              <div>
                <CardTitle>Ranked Anomalies ({total})</CardTitle>
                <CardDescription>
                  Click Inspect on any row to examine raw log provenance and recalculated window metrics
                </CardDescription>
              </div>
              <FilterBar className="p-2 bg-transparent border-0">
                <Filter className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                <Select value={serviceFilter} onChange={(e) => setServiceFilter(e.target.value)}>
                  <option value="">All services</option>
                  {servicesList.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </Select>
                <Select value={severityFilter} onChange={(e) => setSeverityFilter(e.target.value)}>
                  <option value="">All severities</option>
                  <option value="critical">critical</option>
                  <option value="high">high</option>
                  <option value="medium">medium</option>
                  <option value="low">low</option>
                </Select>
                <Select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                  <option value="">All validation</option>
                  <option value="verified">verified</option>
                  <option value="unverified">unverified</option>
                  <option value="insufficient_evidence">insufficient_evidence</option>
                </Select>
                <Select value={detectorFilter} onChange={(e) => setDetectorFilter(e.target.value)}>
                  <option value="">All detectors</option>
                  {detectorsList.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </Select>
              </FilterBar>
            </CardHeader>
            <CardContent>
              {anomalies.length === 0 ? (
                <EmptyState
                  title="No matching anomalies"
                  description="Adjust your filters or select another analysis run."
                />
              ) : (
                <DataTable>
                  <TableHeader>
                    <TableRow>
                      <TableHead>ID</TableHead>
                      <TableHead>Severity</TableHead>
                      <TableHead>Score</TableHead>
                      <TableHead>Service / Component</TableHead>
                      <TableHead>Finding</TableHead>
                      <TableHead>Detectors</TableHead>
                      <TableHead>Validation</TableHead>
                      <TableHead className="text-right">Evidence</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {anomalies.map((a) => (
                      <TableRow key={a.anomaly_id}>
                        <TableCell className="font-mono text-[11px] font-medium whitespace-nowrap">{a.anomaly_id}</TableCell>
                        <TableCell>
                          <Badge variant={severityVariant(a.severity)}>{a.severity}</Badge>
                        </TableCell>
                        <TableCell className="font-medium tabular-nums whitespace-nowrap">
                          {a.anomaly_score.toFixed(1)}
                        </TableCell>
                        <TableCell className="max-w-[130px] whitespace-nowrap">
                          <div className="truncate font-medium">{a.affected_service}</div>
                          <div className="truncate text-[11px] text-[var(--text-muted)]">
                            {a.affected_component || "—"}
                          </div>
                        </TableCell>
                        <TableCell className="max-w-[200px]">
                          <div className="font-medium truncate">{a.title}</div>
                          <div className="mt-0.5 truncate text-[11px] text-[var(--text-secondary)]">
                            {a.evidence_summary}
                          </div>
                        </TableCell>
                        <TableCell className="max-w-[140px]">
                          <div className="flex flex-wrap gap-1">
                            {a.detected_by.slice(0, 1).map((d) => (
                              <Badge key={d} variant="muted" className="max-w-[115px] truncate">
                                {d}
                              </Badge>
                            ))}
                            {a.detected_by.length > 1 && (
                              <Badge variant="muted">+{a.detected_by.length - 1}</Badge>
                            )}
                          </div>
                        </TableCell>
                        <TableCell>
                          <Badge variant={statusVariant(a.validation_status)}>
                            <StatusIndicator status={a.validation_status} />
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right whitespace-nowrap">
                          <Link
                            href={`/analysis/anomalies/${encodeURIComponent(a.anomaly_id)}?runId=${encodeURIComponent(selectedRun?.id || "")}`}
                            className="inline-flex items-center gap-1 text-xs font-medium text-[var(--accent-link)] hover:underline whitespace-nowrap"
                          >
                            Inspect ({a.supporting_log_ids.length})
                            <ExternalLink className="h-3 w-3" />
                          </Link>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </DataTable>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}

export default function AnomalyDashboardPage() {
  return (
    <Suspense fallback={<LoadingState rows={3} />}>
      <AnomalyDashboardContent />
    </Suspense>
  );
}
