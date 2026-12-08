"use client";

import React, { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  Activity,
  BarChart3,
  Clock,
  Download,
  Filter,
  Server,
  ShieldAlert,
  UploadCloud,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "@/lib/api";
import {
  CHART_AXIS_PROPS,
  CHART_GRID_PROPS,
  CHART_TOOLTIP_STYLE,
  SEMANTIC_SEVERITY_COLORS,
} from "@/lib/chart-theme";
import { formatDuration, formatNumber } from "@/lib/utils";
import type { ExplorationGroup, ProcessingJob } from "@/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Modal } from "@/components/ui/dialog";
import { Input, Select } from "@/components/ui/input";
import {
  ChartCard,
  DataTable,
  EmptyState,
  ErrorBanner,
  FilterBar,
  LoadingState,
  MetricCard,
  PageHeader,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";

function ExploreDashboardInner() {
  const searchParams = useSearchParams();
  const initialJobId = searchParams.get("jobId") || "";

  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string>(initialJobId);
  const [activeTab, setActiveTab] = useState<"trends" | "metrics" | "schema">("trends");

  const [service, setService] = useState("");
  const [component, setComponent] = useState("");
  const [level, setLevel] = useState("");
  const [fromTime, setFromTime] = useState("");
  const [toTime, setToTime] = useState("");
  const [selectedMetric, setSelectedMetric] = useState("latency_ms");

  const [baseSummary, setBaseSummary] = useState<ExplorationGroup | null>(null);
  const [summary, setSummary] = useState<ExplorationGroup | null>(null);
  const [histogram, setHistogram] = useState<Array<{ bucket: string; count: number }>>([]);
  const [evidenceModal, setEvidenceModal] = useState<{
    title: string;
    raw_log: string;
    meta: string;
  } | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .listJobs(1, 50)
      .then((res) => {
        if (cancelled) return;
        const usable = res.items.filter((j) => Boolean(j.exploration_report_path));
        setJobs(usable);
        if (!initialJobId && usable.length > 0) {
          setSelectedJobId(usable[0].id);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed loading jobs");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [initialJobId]);

  useEffect(() => {
    if (!selectedJobId) return;
    let cancelled = false;
    api
      .getExploration(selectedJobId)
      .then((rep) => {
        if (cancelled) return;
        const g = rep.groups?.[0] || null;
        setBaseSummary(g);
        if (g) {
          const metricKeys = Object.keys(g.metrics || {});
          if (metricKeys.length > 0) {
            setSelectedMetric((prev) => (metricKeys.includes(prev) ? prev : metricKeys[0]));
          }
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [selectedJobId]);

  useEffect(() => {
    if (!selectedJobId) return;
    let cancelled = false;
    api
      .getResultMetrics(selectedJobId, {
        service: service || undefined,
        component: component || undefined,
        level: level || undefined,
        from_time: fromTime || undefined,
        to_time: toTime || undefined,
        metric_name: selectedMetric,
      })
      .then((res) => {
        if (cancelled) return;
        setSummary(res.summary);
        setHistogram(res.histogram || []);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load exploration data");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedJobId, service, component, level, fromTime, toTime, selectedMetric]);

  const serviceOptions = useMemo(() => Object.keys(baseSummary?.services || {}), [baseSummary]);
  const componentOptions = useMemo(
    () =>
      (baseSummary?.components || [])
        .filter((c) => !service || c.service === service)
        .map((c) => c.component),
    [baseSummary, service]
  );
  const metricKeys = useMemo(() => Object.keys(summary?.metrics || {}), [summary]);

  if (!loading && jobs.length === 0) {
    return (
      <EmptyState
        icon={BarChart3}
        title="No Exploration Reports Available"
        description="Upload and extract a log dataset first to unlock service, severity, metric, and pattern analytics."
        action={
          <Link href="/upload">
            <Button size="sm">
              <UploadCloud className="h-3.5 w-3.5" />
              Upload Log File
            </Button>
          </Link>
        }
      />
    );
  }

  const serviceChartData = summary
    ? Object.entries(summary.services || {})
        .slice(0, 10)
        .map(([name, info]) => ({
          name,
          logs: info.logs,
          errors: (info.severity_counts?.ERROR || 0) + (info.severity_counts?.CRITICAL || 0),
          warnings: info.severity_counts?.WARNING || 0,
        }))
    : [];

  const severityData = summary
    ? Object.entries(summary.severity_counts || {}).map(([sev, count]) => ({
        severity: sev,
        count,
      }))
    : [];

  const eventData = summary
    ? Object.entries(summary.event_counts || {})
        .slice(0, 10)
        .map(([name, count]) => ({ name, count }))
    : [];

  const httpStatusData = summary
    ? Object.entries(summary.http_status_counts || {}).map(([code, count]) => ({
        code,
        count,
      }))
    : [];

  const fieldCoverageData = summary
    ? Object.entries(summary.field_coverage || {}).map(([field, info]) => ({
        field,
        coverage_pct: info.coverage_pct,
        present: info.present,
        missing: info.missing_or_empty,
      }))
    : [];

  const dynamicCovData = summary
    ? Object.entries(summary.dynamic_field_coverage || {}).map(([field, info]) => ({
        field,
        coverage_pct: info.coverage_pct,
        present: info.present,
      }))
    : [];

  const resourceMetricsExist = Boolean(
    summary?.metrics &&
      ["physical_ram_mb", "used_ram_mb", "physical_disk_gb", "used_disk_gb", "total_vcpus", "used_vcpus"].some(
        (k) => k in summary.metrics
      )
  );

  const totalHttpRequests = summary
    ? Object.values(summary.services || {}).reduce((acc, s) => acc + (s.http_requests || 0), 0)
    : 0;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Dataset Exploration"
        description="Observed log volumes, severity distributions, heuristic event previews, and finite metric distributions."
        actions={
          selectedJobId ? (
            <>
              <a href={api.getDownloadExplorationMdUrl(selectedJobId)} download>
                <Button variant="secondary" size="sm">
                  <Download className="h-3.5 w-3.5" />
                  Export Markdown
                </Button>
              </a>
              <Link href={`/results/${selectedJobId}`}>
                <Button size="sm">Inspect Logs</Button>
              </Link>
            </>
          ) : null
        }
      />

      {/* Filter Bar */}
      <FilterBar className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
        <div>
          <label className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">
            Dataset / Run
          </label>
          <Select
            className="w-full"
            value={selectedJobId}
            onChange={(e) => {
              setService("");
              setComponent("");
              setLevel("");
              setSelectedJobId(e.target.value);
            }}
          >
            {jobs.map((j) => (
              <option key={j.id} value={j.id}>
                {j.format_name || "unknown"} / {j.run_id}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">
            Service
          </label>
          <Select
            className="w-full"
            value={service}
            onChange={(e) => {
              setService(e.target.value);
              setComponent("");
            }}
          >
            <option value="">All Services</option>
            {serviceOptions.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">
            Component
          </label>
          <Select
            className="w-full"
            value={component}
            onChange={(e) => setComponent(e.target.value)}
          >
            <option value="">All Components</option>
            {Array.from(new Set(componentOptions)).map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">
            Severity
          </label>
          <Select className="w-full" value={level} onChange={(e) => setLevel(e.target.value)}>
            <option value="">All Severities</option>
            {Object.keys(baseSummary?.severity_counts || {}).map((lvl) => (
              <option key={lvl} value={lvl}>
                {lvl}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">
            From (ISO)
          </label>
          <Input
            value={fromTime}
            onChange={(e) => setFromTime(e.target.value)}
            placeholder="2017-05-16T00:00:00"
          />
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">
            To (ISO)
          </label>
          <div className="flex gap-1.5">
            <Input
              value={toTime}
              onChange={(e) => setToTime(e.target.value)}
              placeholder="2017-05-16T06:00:00"
            />
            {(service || component || level || fromTime || toTime) && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setService("");
                  setComponent("");
                  setLevel("");
                  setFromTime("");
                  setToTime("");
                }}
                title="Clear filters"
              >
                <Filter className="h-3.5 w-3.5" />
              </Button>
            )}
          </div>
        </div>
      </FilterBar>

      {error && <ErrorBanner message={error} />}
      {loading && !summary && <LoadingState rows={3} />}

      {summary && (
        <>
          {/* 4 Compact SnowUI KPI Cards */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              tone="blue"
              label="Matched Logs"
              value={formatNumber(summary.total_logs)}
              subtext={`Span ${formatDuration(summary.duration_seconds)}`}
              icon={Activity}
            />
            <MetricCard
              tone="lavender"
              label="Active Services"
              value={Object.keys(summary.services || {}).length}
              subtext={`${(summary.components || []).length} distinct components`}
              icon={Server}
            />
            <MetricCard
              tone="blue"
              label="Error & Critical Rate"
              value={`${summary.overall_error_or_critical_log_pct.toFixed(2)}%`}
              subtext={`Warning rate ${summary.overall_warning_log_pct.toFixed(2)}%`}
              icon={ShieldAlert}
            />
            <MetricCard
              tone="lavender"
              label="Tracked Patterns"
              value={formatNumber(summary.tracked_distinct_patterns)}
              subtext={
                summary.first_timestamp
                  ? `${summary.first_timestamp.slice(0, 19)}`
                  : "No timestamps present"
              }
              icon={Clock}
            />
          </div>

          {/* Segmented Section Tabs */}
          <div className="flex flex-wrap gap-1 border-b border-[var(--border-subtle)] pb-2.5">
            {[
              { id: "trends", label: "Trends & Services" },
              { id: "metrics", label: "Metrics & HTTP Performance" },
              { id: "schema", label: "Field Availability & Patterns" },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setActiveTab(t.id as typeof activeTab)}
                className={`rounded-lg px-3.5 py-1.5 text-xs transition-colors cursor-pointer ${
                  activeTab === t.id
                    ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          {activeTab === "trends" && (
            <div className="space-y-6">
              <ChartCard
                title="Log Volume, Warnings & Errors Over Time"
                description={`${summary.first_timestamp || "—"} to ${summary.last_timestamp || "—"}`}
                contentClassName="h-72"
              >
                {summary.timeline && summary.timeline.length > 0 ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={summary.timeline} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
                      <CartesianGrid {...CHART_GRID_PROPS} />
                      <XAxis
                        dataKey="window_start"
                        {...CHART_AXIS_PROPS}
                        tickFormatter={(v) => String(v).slice(11, 16) || v}
                      />
                      <YAxis {...CHART_AXIS_PROPS} />
                      <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                      <Line
                        type="linear"
                        dataKey="logs"
                        name="Total Logs"
                        stroke="var(--chart-1)"
                        strokeWidth={2}
                        dot={false}
                      />
                      <Line
                        type="linear"
                        dataKey="warnings"
                        name="Warnings"
                        stroke="#f59e0b"
                        strokeDasharray="4 4"
                        strokeWidth={1.75}
                        dot={false}
                      />
                      <Line
                        type="linear"
                        dataKey="errors"
                        name="Errors / Critical"
                        stroke="#ef4444"
                        strokeWidth={2}
                        dot={false}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-[var(--text-muted)]">
                    No valid timestamps available for time-series trending.
                  </div>
                )}
              </ChartCard>

              <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
                <ChartCard
                  title="Service Volume"
                  description="Records per service"
                  contentClassName="h-72"
                >
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={serviceChartData}
                      layout="vertical"
                      margin={{ left: 10, right: 16 }}
                    >
                      <CartesianGrid {...CHART_GRID_PROPS} horizontal={false} vertical />
                      <XAxis type="number" {...CHART_AXIS_PROPS} />
                      <YAxis type="category" dataKey="name" {...CHART_AXIS_PROPS} width={105} />
                      <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                      <Bar dataKey="logs" name="Logs" fill="var(--chart-2)" radius={[0, 6, 6, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </ChartCard>

                <ChartCard
                  title="Severity Distribution"
                  description="Normalized log levels"
                  contentClassName="h-72"
                >
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={severityData}>
                      <CartesianGrid {...CHART_GRID_PROPS} />
                      <XAxis dataKey="severity" {...CHART_AXIS_PROPS} />
                      <YAxis {...CHART_AXIS_PROPS} />
                      <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                      <Bar dataKey="count" name="Records" radius={[6, 6, 6, 6]} barSize={26}>
                        {severityData.map((entry) => (
                          <Cell
                            key={entry.severity}
                            fill={SEMANTIC_SEVERITY_COLORS[entry.severity] || "var(--chart-5)"}
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </ChartCard>

                <ChartCard
                  title="Heuristic Event Categories"
                  description="First-match preview labels (not verified anomalies)"
                  contentClassName="h-72"
                >
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={eventData} layout="vertical" margin={{ left: 15, right: 16 }}>
                      <CartesianGrid {...CHART_GRID_PROPS} horizontal={false} vertical />
                      <XAxis type="number" {...CHART_AXIS_PROPS} />
                      <YAxis type="category" dataKey="name" {...CHART_AXIS_PROPS} width={125} />
                      <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                      <Bar dataKey="count" name="Count" fill="var(--chart-3)" radius={[0, 6, 6, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </ChartCard>
              </div>
            </div>
          )}

          {activeTab === "metrics" && (
            <div className="space-y-6">
              {metricKeys.length === 0 && httpStatusData.length === 0 && !resourceMetricsExist ? (
                <EmptyState
                  title="No Quantitative Metrics Present"
                  description="This dataset contains no parsed HTTP statuses, numeric latency fields, or dynamic measurements."
                />
              ) : (
                <>
                  <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
                    {metricKeys.length > 0 && (
                      <ChartCard
                        className={httpStatusData.length > 0 ? "lg:col-span-7" : "lg:col-span-12"}
                        title="Numerical & Dynamic Metric Distribution"
                        description="Finite observed measurements only (missing values excluded, never zero-filled)"
                        actions={
                          <Select
                            value={selectedMetric}
                            onChange={(e) => setSelectedMetric(e.target.value)}
                          >
                            {metricKeys.map((mk) => (
                              <option key={mk} value={mk}>
                                {mk} {summary.metrics[mk]?.is_dynamic ? "(Dynamic)" : ""}
                              </option>
                            ))}
                          </Select>
                        }
                        contentClassName="space-y-5"
                      >
                        <div className="h-56">
                          {histogram.length > 0 ? (
                            <ResponsiveContainer width="100%" height="100%">
                              <BarChart data={histogram}>
                                <CartesianGrid {...CHART_GRID_PROPS} />
                                <XAxis dataKey="bucket" {...CHART_AXIS_PROPS} />
                                <YAxis {...CHART_AXIS_PROPS} />
                                <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                                <Bar
                                  dataKey="count"
                                  name="Observations"
                                  fill="var(--chart-2)"
                                  radius={[6, 6, 0, 0]}
                                />
                              </BarChart>
                            </ResponsiveContainer>
                          ) : (
                            <div className="flex h-full items-center justify-center text-xs text-[var(--text-muted)]">
                              No valid observations for {selectedMetric}.
                            </div>
                          )}
                        </div>

                        <DataTable>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Metric</TableHead>
                              <TableHead>Obs Count</TableHead>
                              <TableHead>Mean</TableHead>
                              <TableHead>P50</TableHead>
                              <TableHead>P95</TableHead>
                              <TableHead>P99</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {Object.entries(summary.metrics).map(([k, m]) => (
                              <TableRow key={k}>
                                <TableCell className="font-mono text-[11px]">
                                  {k}{" "}
                                  {m.is_dynamic && (
                                    <Badge variant="teal" className="ml-1">
                                      Dynamic
                                    </Badge>
                                  )}
                                </TableCell>
                                <TableCell className="tabular-nums">
                                  {formatNumber(m.count)}
                                </TableCell>
                                <TableCell className="tabular-nums">{m.mean}</TableCell>
                                <TableCell className="tabular-nums">{m.p50}</TableCell>
                                <TableCell className="tabular-nums">{m.p95}</TableCell>
                                <TableCell className="tabular-nums">{m.p99}</TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </DataTable>
                      </ChartCard>
                    )}

                    {httpStatusData.length > 0 && (
                      <ChartCard
                        className={metricKeys.length > 0 ? "lg:col-span-5" : "lg:col-span-12"}
                        title="HTTP Status Distribution"
                        description={`${formatNumber(totalHttpRequests)} HTTP requests`}
                        contentClassName="h-72"
                      >
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={httpStatusData}>
                            <CartesianGrid {...CHART_GRID_PROPS} />
                            <XAxis dataKey="code" {...CHART_AXIS_PROPS} />
                            <YAxis {...CHART_AXIS_PROPS} />
                            <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
                            <Bar dataKey="count" name="Responses" radius={[6, 6, 0, 0]} barSize={28}>
                              {httpStatusData.map((d) => (
                                <Cell
                                  key={d.code}
                                  fill={
                                    d.code.startsWith("5")
                                      ? "#ef4444"
                                      : d.code.startsWith("4")
                                      ? "#f59e0b"
                                      : "var(--chart-4)"
                                  }
                                />
                              ))}
                            </Bar>
                          </BarChart>
                        </ResponsiveContainer>
                      </ChartCard>
                    )}
                  </div>

                  {resourceMetricsExist && (
                    <Card>
                      <CardHeader>
                        <CardTitle>Reported Resource Accounting Snapshots</CardTitle>
                        <CardDescription>
                          Allocated RAM, disk, and vCPUs reported by the source — not live host utilization
                        </CardDescription>
                      </CardHeader>
                      <CardContent className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6 text-xs">
                        {[
                          "physical_ram_mb",
                          "used_ram_mb",
                          "physical_disk_gb",
                          "used_disk_gb",
                          "total_vcpus",
                          "used_vcpus",
                        ]
                          .filter((k) => summary.metrics[k])
                          .map((k) => (
                            <div
                              key={k}
                              className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3"
                            >
                              <div className="text-[11px] text-[var(--text-secondary)]">
                                {summary.metrics[k].description}
                              </div>
                              <div className="mt-1 text-base font-semibold tabular-nums">
                                {summary.metrics[k].mean}
                              </div>
                              <div className="text-[10px] text-[var(--text-muted)]">
                                min {summary.metrics[k].min} · max {summary.metrics[k].max}
                              </div>
                            </div>
                          ))}
                      </CardContent>
                    </Card>
                  )}
                </>
              )}
            </div>
          )}

          {activeTab === "schema" && (
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle>Field Availability & Missing-Field Analysis</CardTitle>
                  <CardDescription>Optional fields remain null when absent</CardDescription>
                </CardHeader>
                <CardContent className="max-h-[440px] space-y-2.5 overflow-y-auto">
                  {dynamicCovData.length > 0 && (
                    <div className="mb-3 space-y-2 border-b border-[var(--border-subtle)] pb-3">
                      <div className="text-[11px] font-semibold text-[var(--text-secondary)]">
                        Dynamic Discovered Attributes
                      </div>
                      {dynamicCovData.map((d) => (
                        <div key={d.field} className="flex items-center gap-3 text-xs">
                          <span className="w-40 truncate font-mono text-[11px] text-[var(--text-primary)]">
                            {d.field}
                          </span>
                          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--bg-muted)]">
                            <div
                              className="h-full rounded-full bg-[var(--chart-2)]"
                              style={{ width: `${d.coverage_pct}%` }}
                            />
                          </div>
                          <span className="w-14 text-right text-[11px] tabular-nums text-[var(--text-secondary)]">
                            {d.coverage_pct.toFixed(1)}%
                          </span>
                        </div>
                      ))}
                    </div>
                  )}

                  {fieldCoverageData.map((f) => (
                    <div key={f.field} className="flex items-center gap-3 text-xs">
                      <span className="w-40 truncate font-mono text-[11px] text-[var(--text-secondary)]">
                        {f.field}
                      </span>
                      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--bg-muted)]">
                        <div
                          className="h-full rounded-full bg-[var(--accent-primary)]"
                          style={{ width: `${f.coverage_pct}%` }}
                        />
                      </div>
                      <span className="w-14 text-right text-[11px] tabular-nums text-[var(--text-muted)]">
                        {f.coverage_pct.toFixed(1)}%
                      </span>
                    </div>
                  ))}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Frequent Masked Patterns & Evidence</CardTitle>
                  <CardDescription>Click any row to inspect supporting raw log line</CardDescription>
                </CardHeader>
                <CardContent className="max-h-[440px] overflow-y-auto">
                  <DataTable>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Component</TableHead>
                        <TableHead>Masked Pattern</TableHead>
                        <TableHead className="text-right">Count</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {(summary.top_patterns || []).map((pat, i) => (
                        <TableRow
                          key={i}
                          className="cursor-pointer"
                          onClick={() =>
                            setEvidenceModal({
                              title: `${pat.service} / ${pat.component}`,
                              raw_log: pat.evidence.raw_log,
                              meta: `${pat.evidence.source_file}:${pat.evidence.line_number} · ${pat.evidence.timestamp} · ${pat.evidence.level}`,
                            })
                          }
                        >
                          <TableCell className="max-w-28 truncate font-mono text-[11px] text-[var(--text-secondary)]">
                            {pat.component}
                          </TableCell>
                          <TableCell className="max-w-[180px] sm:max-w-[220px] truncate font-mono text-[11px]">
                            {pat.pattern}
                          </TableCell>
                          <TableCell className="text-right tabular-nums whitespace-nowrap">
                            {formatNumber(pat.count)}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </DataTable>
                </CardContent>
              </Card>
            </div>
          )}
        </>
      )}

      <Modal
        open={Boolean(evidenceModal)}
        onClose={() => setEvidenceModal(null)}
        title={evidenceModal?.title || "Supporting Evidence"}
        subtitle={evidenceModal?.meta}
      >
        {evidenceModal && (
          <pre className="whitespace-pre-wrap break-all rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 font-mono text-xs text-[var(--text-primary)]">
            {evidenceModal.raw_log}
          </pre>
        )}
      </Modal>
    </div>
  );
}

export default function ExplorePage() {
  return (
    <Suspense fallback={<LoadingState rows={3} />}>
      <ExploreDashboardInner />
    </Suspense>
  );
}
