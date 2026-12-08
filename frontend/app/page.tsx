"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Database,
  Layers,
  ListChecks,
  MessageSquare,
  Network,
  RefreshCw,
  TrendingUp,
  UploadCloud,
  Workflow,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "@/lib/api";
import {
  CHART_AXIS_PROPS,
  CHART_GRID_PROPS,
  CHART_SERIES,
  CHART_TOOLTIP_STYLE,
  SEMANTIC_SEVERITY_COLORS,
} from "@/lib/chart-theme";
import { formatCoverage, formatDateTime, formatDuration, formatNumber } from "@/lib/utils";
import type { AnalysisRun, ExplorationGroup, OverviewStats } from "@/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  ChartCard,
  DataTable,
  EmptyState,
  ErrorBanner,
  LoadingState,
  MetricCard,
  PageHeader,
  StatusIndicator,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export default function OverviewPage() {
  const [data, setData] = useState<OverviewStats | null>(null);
  const [runs, setRuns] = useState<AnalysisRun[]>([]);
  const [exploration, setExploration] = useState<ExplorationGroup | null>(null);
  const [trendTab, setTrendTab] = useState<"timeline" | "jobs">("timeline");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAll = async () => {
    setLoading(true);
    setError(null);
    try {
      const [overviewRes, runsRes] = await Promise.all([
        api.getOverview(),
        api.listAnalysisRuns(15).catch(() => [] as AnalysisRun[]),
      ]);
      setData(overviewRes);
      setRuns(runsRes);
      const jobWithExp = overviewRes.recent_jobs.find((j) => Boolean(j.exploration_report_path));
      if (jobWithExp) {
        api
          .getExploration(jobWithExp.id)
          .then((rep) => setExploration(rep.groups?.[0] || null))
          .catch(() => setExploration(null));
      } else {
        setExploration(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load overview metrics");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api.getOverview(),
      api.listAnalysisRuns(15).catch(() => [] as AnalysisRun[]),
    ])
      .then(([overviewRes, runsRes]) => {
        if (cancelled) return;
        setData(overviewRes);
        setRuns(runsRes);
        setError(null);
        const jobWithExp = overviewRes.recent_jobs.find((j) => Boolean(j.exploration_report_path));
        if (jobWithExp) {
          api
            .getExploration(jobWithExp.id)
            .then((rep) => {
              if (!cancelled) setExploration(rep.groups?.[0] || null);
            })
            .catch(() => {});
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load overview");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const totalReuses = useMemo(
    () => (data?.parser_reuse_stats || []).reduce((acc, p) => acc + p.reuse_count, 0),
    [data]
  );

  const latestRun = runs[0] || null;
  const totalVerifiedAnomalies = useMemo(
    () => runs.reduce((acc, r) => acc + (r.verified_anomalies || 0), 0),
    [runs]
  );
  const latestDay2Run = useMemo(
    () => runs.find((r) => (r.correlated_incidents ?? 0) > 0 || (r.recommendations_count ?? 0) > 0) || latestRun,
    [runs, latestRun]
  );

  const timelineData = useMemo(() => {
    if (trendTab === "timeline" && exploration?.timeline && exploration.timeline.length > 0) {
      return exploration.timeline.map((pt) => ({
        label: pt.window_start.slice(11, 16) || pt.window_start,
        primary: pt.logs,
        secondary: pt.errors + pt.warnings,
      }));
    }
    return (data?.recent_jobs || [])
      .slice()
      .reverse()
      .map((j) => ({
        label: (j.original_filename || j.run_id).slice(0, 14),
        primary: j.parsed_records,
        secondary: j.rejected_records,
      }));
  }, [trendTab, exploration, data]);

  const serviceBreakdown = useMemo(() => {
    if (exploration?.services && Object.keys(exploration.services).length > 0) {
      return Object.entries(exploration.services)
        .slice(0, 6)
        .map(([name, info]) => ({ name, count: info.logs }));
    }
    return (data?.parser_reuse_stats || []).slice(0, 6).map((p) => ({
      name: p.format_name,
      count: p.reuse_count,
    }));
  }, [exploration, data]);

  const severitySlices = useMemo(() => {
    if (!exploration?.severity_counts) return [];
    const entries = Object.entries(exploration.severity_counts).filter(([, v]) => v > 0);
    const total = entries.reduce((acc, [, v]) => acc + v, 0) || 1;
    return entries.slice(0, 5).map(([name, count]) => ({
      name,
      count,
      pct: ((count / total) * 100).toFixed(1),
    }));
  }, [exploration]);

  const maxReuse = Math.max(1, ...(data?.parser_reuse_stats || []).map((p) => p.reuse_count));

  return (
    <div className="space-y-6">
      <PageHeader
        title="Overview"
        description="Deterministic log extraction, format coverage, and verified Day 1 anomaly telemetry."
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={() => void loadAll()} disabled={loading}>
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </Button>
            <Link href="/analysis">
              <Button variant="secondary" size="sm">
                <Workflow className="h-3.5 w-3.5" />
                Run Analysis
              </Button>
            </Link>
            <Link href="/upload">
              <Button size="sm">
                <UploadCloud className="h-3.5 w-3.5" />
                Upload Logs
              </Button>
            </Link>
          </>
        }
      />

      {error && <ErrorBanner message={error} />}

      {/* 4 Signature SnowUI Tinted KPI Cards */}
      {loading && !data ? (
        <LoadingState rows={2} />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              tone="blue"
              label="Processed Logs"
              value={formatNumber(data?.total_processed_logs ?? 0)}
              subtext={`${formatNumber(data?.total_uploaded_files ?? 0)} uploaded files`}
              icon={Activity}
            />
            <MetricCard
              tone="lavender"
              label="Avg Parsing Coverage"
              value={`${(data?.average_parsing_coverage ?? 0).toFixed(2)}%`}
              subtext={`${formatNumber(data?.recognized_log_formats ?? 0)} recognized formats`}
              icon={CheckCircle2}
            />
            <MetricCard
              tone="blue"
              label="Verified Anomalies"
              value={formatNumber(totalVerifiedAnomalies)}
              subtext={
                latestRun
                  ? `Latest: ${latestRun.verified_anomalies} verified · ${latestRun.correlated_incidents ?? 0} incidents`
                  : `${runs.length} analysis runs`
              }
              icon={AlertTriangle}
            />
            <MetricCard
              tone="lavender"
              label="Deterministic Parsers"
              value={formatNumber(data?.active_parser_configurations ?? 0)}
              subtext={`${formatNumber(totalReuses)} reuses · ${data?.total_dynamic_fields ?? 0} dynamic fields`}
              icon={Layers}
            />
          </div>

          {/* Day 2 Predictive Incident Intelligence Row */}
          {latestDay2Run && (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-4">
              <Link
                href={`/analysis/correlations?runId=${encodeURIComponent(latestDay2Run.id)}`}
                className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 hover:bg-[var(--bg-muted)] transition-colors"
              >
                <div className="flex items-center justify-between text-xs font-medium text-[var(--text-secondary)]">
                  <span>Correlated Incidents</span>
                  <Network className="h-4 w-4" />
                </div>
                <div className="mt-2 text-xl font-semibold tabular-nums">
                  {latestDay2Run.correlated_incidents ?? 0}
                </div>
                <div className="mt-1 text-[11px] text-[var(--accent-link)]">Inspect graphs & timelines →</div>
              </Link>
              <Link
                href={`/analysis/predictions?runId=${encodeURIComponent(latestDay2Run.id)}`}
                className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 hover:bg-[var(--bg-muted)] transition-colors"
              >
                <div className="flex items-center justify-between text-xs font-medium text-[var(--text-secondary)]">
                  <span>Predicted Risks</span>
                  <TrendingUp className="h-4 w-4" />
                </div>
                <div className="mt-2 text-xl font-semibold tabular-nums">
                  {latestDay2Run.predicted_risks ?? 0}
                </div>
                <div className="mt-1 text-[11px] text-[var(--accent-link)]">View forecasts & risk →</div>
              </Link>
              <Link
                href={`/analysis/recommendations?runId=${encodeURIComponent(latestDay2Run.id)}`}
                className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 hover:bg-[var(--bg-muted)] transition-colors"
              >
                <div className="flex items-center justify-between text-xs font-medium text-[var(--text-secondary)]">
                  <span>Validated Actions</span>
                  <ListChecks className="h-4 w-4" />
                </div>
                <div className="mt-2 text-xl font-semibold tabular-nums">
                  {latestDay2Run.recommendations_count ?? 0}
                </div>
                <div className="mt-1 text-[11px] text-[var(--accent-link)]">Diagnostics & approvals →</div>
              </Link>
              <Link
                href={`/analysis/advisor?runId=${encodeURIComponent(latestDay2Run.id)}`}
                className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--kpi-blue)] p-4 hover:opacity-95 transition-opacity"
              >
                <div className="flex items-center justify-between text-xs font-medium text-[var(--text-primary)]">
                  <span>AI Operational Advisor</span>
                  <MessageSquare className="h-4 w-4" />
                </div>
                <div className="mt-2 text-sm font-semibold text-[var(--text-primary)]">
                  Ask {latestDay2Run.dataset} Q&amp;A
                </div>
                <div className="mt-1 text-[11px] text-[var(--text-secondary)]">18 evidence-backed tools →</div>
              </Link>
            </div>
          )}

          {/* Main Asymmetric Grid Row 1: 8-col Trend Chart + 4-col Format Reuse List */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <ChartCard
              className="lg:col-span-8"
              title={
                trendTab === "timeline" && exploration?.timeline?.length
                  ? "Log Volume & Alerts"
                  : "Ingestion Record Throughput"
              }
              description={
                trendTab === "timeline" && exploration?.timeline?.length
                  ? `${exploration.dataset} · ${exploration.first_timestamp || ""} to ${exploration.last_timestamp || ""}`
                  : "Parsed vs rejected log counts across recent runs"
              }
              actions={
                <div className="flex items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-0.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setTrendTab("timeline")}
                    className={`rounded-md px-2.5 py-1 transition-colors cursor-pointer ${
                      trendTab === "timeline"
                        ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                        : "text-[var(--text-muted)]"
                    }`}
                  >
                    Timeline
                  </button>
                  <button
                    type="button"
                    onClick={() => setTrendTab("jobs")}
                    className={`rounded-md px-2.5 py-1 transition-colors cursor-pointer ${
                      trendTab === "jobs"
                        ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                        : "text-[var(--text-muted)]"
                    }`}
                  >
                    Runs
                  </button>
                </div>
              }
              contentClassName="h-68"
            >
              {timelineData.length > 0 ? (
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={timelineData} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
                    <CartesianGrid {...CHART_GRID_PROPS} />
                    <XAxis dataKey="label" {...CHART_AXIS_PROPS} />
                    <YAxis {...CHART_AXIS_PROPS} />
                    <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                    <Line
                      type="monotone"
                      dataKey="primary"
                      name={trendTab === "timeline" && exploration?.timeline?.length ? "Log Volume" : "Parsed"}
                      stroke="var(--chart-1)"
                      strokeWidth={2}
                      dot={false}
                      activeDot={{ r: 4 }}
                    />
                    <Line
                      type="monotone"
                      dataKey="secondary"
                      name={
                        trendTab === "timeline" && exploration?.timeline?.length
                          ? "Warnings + Errors"
                          : "Rejected"
                      }
                      stroke="var(--chart-5)"
                      strokeDasharray="4 4"
                      strokeWidth={1.75}
                      dot={false}
                    />
                  </LineChart>
                </ResponsiveContainer>
              ) : (
                <div className="flex h-full items-center justify-center text-xs text-[var(--text-muted)]">
                  Ingest a log file to populate time-series volume curves.
                </div>
              )}
            </ChartCard>

            <Card className="lg:col-span-4">
              <CardHeader className="flex flex-row items-center justify-between space-y-0">
                <div>
                  <CardTitle>Format Reuse</CardTitle>
                  <CardDescription>Zero LLM calls when matched</CardDescription>
                </div>
                <Link
                  href="/parsers"
                  className="text-xs font-medium text-[var(--accent-link)] hover:underline"
                >
                  Registry
                </Link>
              </CardHeader>
              <CardContent className="space-y-3.5 pt-2">
                {(data?.parser_reuse_stats || []).slice(0, 6).map((p) => {
                  const pct = Math.max(8, Math.round((p.reuse_count / maxReuse) * 100));
                  return (
                    <div key={p.parser_version_id} className="space-y-1.5">
                      <div className="flex items-center justify-between text-xs">
                        <span className="truncate font-medium text-[var(--text-primary)]">
                          {p.format_name}
                        </span>
                        <span className="text-[11px] font-medium tabular-nums text-[var(--text-secondary)]">
                          {formatNumber(p.reuse_count)}×
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-muted)]">
                        <div
                          className="h-full rounded-full bg-[var(--accent-primary)] transition-all"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
                {(!data || data.parser_reuse_stats.length === 0) && (
                  <div className="py-8 text-center text-xs text-[var(--text-muted)]">
                    No active parser reuse statistics yet.
                  </div>
                )}
              </CardContent>
            </Card>
          </div>

          {/* Main Asymmetric Grid Row 2: Vertical Pastel Bar Chart + Severity Donut + Governance */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <ChartCard
              className="lg:col-span-6"
              title={
                exploration?.services && Object.keys(exploration.services).length > 0
                  ? "Service Volume Breakdown"
                  : "Top Parser Reuse Volume"
              }
              description={
                exploration?.services
                  ? "Extracted log count by service component"
                  : "Matched runs per parser format"
              }
              contentClassName="h-60 min-w-0"
            >
              {serviceBreakdown.length > 0 ? (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={serviceBreakdown} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
                    <CartesianGrid {...CHART_GRID_PROPS} />
                    <XAxis dataKey="name" {...CHART_AXIS_PROPS} interval={0} fontSize={10} />
                    <YAxis {...CHART_AXIS_PROPS} />
                    <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                    <Bar dataKey="count" name="Records" radius={[6, 6, 6, 6]} barSize={26}>
                      {serviceBreakdown.map((_, idx) => (
                        <Cell key={idx} fill={CHART_SERIES[idx % CHART_SERIES.length]} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <div className="flex h-full items-center justify-center text-xs text-[var(--text-muted)]">
                  No service telemetry recorded yet.
                </div>
              )}
            </ChartCard>

            <ChartCard
              className="lg:col-span-6"
              title="Severity Distribution & Schema Governance"
              description="Normalized log levels across latest dataset plus schema state"
              contentClassName="flex flex-col justify-between gap-4 sm:flex-row sm:items-center min-w-0"
            >
              {severitySlices.length > 0 ? (
                <>
                  <div className="h-40 w-40 mx-auto sm:mx-0 shrink-0">
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie
                          data={severitySlices}
                          dataKey="count"
                          nameKey="name"
                          innerRadius={38}
                          outerRadius={62}
                          paddingAngle={3}
                          stroke="none"
                        >
                          {severitySlices.map((s) => (
                            <Cell
                              key={s.name}
                              fill={SEMANTIC_SEVERITY_COLORS[s.name] || "var(--chart-2)"}
                            />
                          ))}
                        </Pie>
                        <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                      </PieChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="min-w-0 flex-1 space-y-2 text-xs">
                    {severitySlices.map((s) => (
                      <div key={s.name} className="flex items-center justify-between gap-2 min-w-0">
                        <div className="flex items-center gap-2 min-w-0">
                          <span
                            className="h-2 w-2 shrink-0 rounded-full"
                            style={{
                              backgroundColor:
                                SEMANTIC_SEVERITY_COLORS[s.name] || "var(--chart-2)",
                            }}
                          />
                          <span className="truncate text-[var(--text-primary)]">{s.name}</span>
                        </div>
                        <span className="shrink-0 tabular-nums text-[var(--text-secondary)]">
                          {s.pct}%
                        </span>
                      </div>
                    ))}
                    <div className="border-t border-[var(--border-subtle)] pt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-secondary)]">
                      <span className="inline-flex items-center gap-1 truncate">
                        <Database className="h-3.5 w-3.5 shrink-0" /> 28 + {data?.total_dynamic_fields ?? 0} dyn
                      </span>
                      <Link href="/schema" className="shrink-0 text-[var(--accent-link)] hover:underline">
                        Inspect
                      </Link>
                    </div>
                  </div>
                </>
              ) : (
                <div className="flex w-full flex-col gap-3 py-4 text-xs text-[var(--text-secondary)]">
                  <div className="flex items-center justify-between rounded-xl bg-[var(--bg-canvas)] px-3.5 py-2.5 border border-[var(--border-subtle)]">
                    <span>Canonical Schema Fields</span>
                    <Badge variant="default">28 columns</Badge>
                  </div>
                  <div className="flex items-center justify-between rounded-xl bg-[var(--bg-canvas)] px-3.5 py-2.5 border border-[var(--border-subtle)]">
                    <span>Dynamic Discovered Fields</span>
                    <Badge variant="teal">{data?.total_dynamic_fields ?? 0} registered</Badge>
                  </div>
                  <div className="flex items-center justify-between rounded-xl bg-[var(--bg-canvas)] px-3.5 py-2.5 border border-[var(--border-subtle)]">
                    <span>LLM-Generated Parsers</span>
                    <Badge variant="muted">{data?.llm_generated_parsers ?? 0}</Badge>
                  </div>
                </div>
              )}
            </ChartCard>
          </div>

          {/* Recent Jobs Table */}
          {!data || data.recent_jobs.length === 0 ? (
            <EmptyState
              icon={UploadCloud}
              title="No log files ingested yet"
              description="Upload a log file to detect known formats deterministically or trigger bounded LLM rule discovery."
              action={
                <Link href="/upload">
                  <Button size="sm">
                    <UploadCloud className="h-3.5 w-3.5" />
                    Upload First Log File
                  </Button>
                </Link>
              }
            />
          ) : (
            <Card>
              <CardHeader className="flex flex-row items-center justify-between space-y-0">
                <div>
                  <CardTitle>Recent Processing Jobs</CardTitle>
                  <CardDescription>Latest extraction and exploration runs</CardDescription>
                </div>
                <Link
                  href="/history"
                  className="inline-flex items-center gap-1 text-xs font-medium text-[var(--accent-link)] hover:underline"
                >
                  All history <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </CardHeader>
              <CardContent>
                <DataTable>
                  <TableHeader>
                    <TableRow>
                      <TableHead>File</TableHead>
                      <TableHead>Format</TableHead>
                      <TableHead>Parser Mode</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Parsed / Total</TableHead>
                      <TableHead>Coverage</TableHead>
                      <TableHead>Duration</TableHead>
                      <TableHead>Created</TableHead>
                      <TableHead className="text-right">Open</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.recent_jobs.map((job) => (
                      <TableRow key={job.id}>
                        <TableCell className="font-medium">
                          {job.original_filename || job.run_id}
                        </TableCell>
                        <TableCell>
                          {job.format_name ? (
                            <Badge variant="default">{job.format_name}</Badge>
                          ) : (
                            <span className="text-[var(--text-muted)]">—</span>
                          )}
                        </TableCell>
                        <TableCell className="text-[var(--text-secondary)]">
                          {job.parser_reused
                            ? "Reused Registry"
                            : job.llm_invocation_count > 0
                            ? `LLM (${job.llm_invocation_count} calls)`
                            : "Evaluating"}
                        </TableCell>
                        <TableCell>
                          <StatusIndicator status={job.status} />
                        </TableCell>
                        <TableCell className="tabular-nums">
                          {formatNumber(job.parsed_records)} / {formatNumber(job.total_records)}
                        </TableCell>
                        <TableCell className="tabular-nums">
                          {formatCoverage(job.parsing_success_rate)}
                        </TableCell>
                        <TableCell className="tabular-nums">
                          {formatDuration(job.duration_seconds)}
                        </TableCell>
                        <TableCell className="text-[var(--text-secondary)] whitespace-nowrap">
                          {formatDateTime(job.created_at)}
                        </TableCell>
                        <TableCell className="text-right space-x-2 whitespace-nowrap">
                          {job.output_csv_path && (
                            <>
                              <Link
                                href={`/results/${job.id}`}
                                className="text-[var(--accent-link)] hover:underline"
                              >
                                Logs
                              </Link>
                              <Link
                                href={`/explore?jobId=${job.id}`}
                                className="text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:underline"
                              >
                                Explore
                              </Link>
                            </>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </DataTable>
              </CardContent>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
