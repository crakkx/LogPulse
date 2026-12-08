"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  BarChart3,
  Columns3,
  Download,
  Eye,
  FileWarning,
  Search,
} from "lucide-react";
import { api } from "@/lib/api";
import { formatCoverage, formatDuration, formatNumber } from "@/lib/utils";
import type { ProcessingJob, StructuredLogRow } from "@/types";
import { Badge, severityVariant, statusVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Modal } from "@/components/ui/dialog";
import { Input, Select } from "@/components/ui/input";
import {
  DataTable,
  ErrorBanner,
  LoadingState,
  MetricCard,
  PageHeader,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";

const DEFAULT_VISIBLE_COLUMNS = [
  "line_number",
  "timestamp",
  "service",
  "level",
  "request_id",
  "message",
];

const ALL_SELECTABLE_COLUMNS = [
  "line_number",
  "timestamp",
  "timestamp_utc",
  "service",
  "component",
  "level",
  "level_raw",
  "host",
  "execution_id",
  "request_id",
  "http_method",
  "http_path",
  "status_code",
  "latency_ms",
  "response_bytes",
  "operation_duration_ms",
  "message",
  "ground_truth",
  "label_code",
];

export function ExtractionResultsView({
  jobId,
  initialSearch = "",
}: {
  jobId: string;
  initialSearch?: string;
}) {
  const [job, setJob] = useState<ProcessingJob | null>(null);
  const [discoveredFields, setDiscoveredFields] = useState<
    Array<{
      field_name: string;
      data_type: string;
      unit: string | null;
      category: string;
      description: string;
      extraction_rule: string | null;
    }>
  >([]);
  const [dynamicKeys, setDynamicKeys] = useState<string[]>([]);

  const [logs, setLogs] = useState<StructuredLogRow[]>([]);
  const [totalLogs, setTotalLogs] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 25;

  const [search, setSearch] = useState(initialSearch);
  const [levelFilter, setLevelFilter] = useState("");
  const [serviceFilter, setServiceFilter] = useState("");
  const [visibleCols, setVisibleCols] = useState<string[]>(DEFAULT_VISIBLE_COLUMNS);
  const [showColPicker, setShowColPicker] = useState(false);

  const [rejections, setRejections] = useState<
    Array<{ line_number: number; reason: string; raw_log: string }>
  >([]);
  const [showRejections, setShowRejections] = useState(false);

  const [selectedRow, setSelectedRow] = useState<StructuredLogRow | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.getJobResults(jobId), api.getJobRejections(jobId, 1, 50)])
      .then(([res, rej]) => {
        if (cancelled) return;
        setJob(res.job);
        setDiscoveredFields(res.newly_discovered_fields || []);
        setDynamicKeys(res.dynamic_attribute_keys || []);
        setRejections(rej.items || []);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load results");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [jobId]);

  useEffect(() => {
    api
      .getResultLogs(jobId, {
        page,
        page_size: pageSize,
        search: search || undefined,
        level: levelFilter || undefined,
        service: serviceFilter || undefined,
      })
      .then((res) => {
        setLogs(res.items);
        setTotalLogs(res.total);
      })
      .catch(() => {});
  }, [jobId, page, search, levelFilter, serviceFilter]);

  const toggleColumn = (col: string) => {
    setVisibleCols((prev) =>
      prev.includes(col) ? prev.filter((c) => c !== col) : [...prev, col]
    );
  };

  if (loading) return <LoadingState rows={3} />;
  if (error || !job) return <ErrorBanner message={error || "Processing job not found."} />;

  const totalPages = Math.max(1, Math.ceil(totalLogs / pageSize));

  return (
    <div className="space-y-6">
      <PageHeader
        title="Log Explorer"
        description={`${job.original_filename} · Run ${job.run_id} · Format ${job.format_name || "unknown"} (v${job.parser_version ?? 1})`}
        badge={<Badge variant={statusVariant(job.status)}>{job.status}</Badge>}
        actions={
          <>
            <a href={api.getDownloadCsvUrl(job.id, "canonical")} download>
              <Button variant="secondary" size="sm">
                <Download className="h-3.5 w-3.5" />
                Canonical CSV
              </Button>
            </a>
            <a href={api.getDownloadCsvUrl(job.id, "extended")} download>
              <Button size="sm">
                <Download className="h-3.5 w-3.5" />
                Extended CSV
              </Button>
            </a>
            {job.rejected_records > 0 && (
              <a href={api.getDownloadRejectionsUrl(job.id)} download>
                <Button variant="outline" size="sm">
                  <FileWarning className="h-3.5 w-3.5" />
                  Rejections ({job.rejected_records})
                </Button>
              </a>
            )}
            <Link href={`/explore?jobId=${job.id}`}>
              <Button variant="outline" size="sm">
                <BarChart3 className="h-3.5 w-3.5" />
                Explore
              </Button>
            </Link>
          </>
        }
      />

      {job.format_drift_detected && job.error_message && (
        <div className="flex items-center gap-2 rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] px-4 py-3 text-xs text-[var(--status-warning-fg)]">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{job.error_message}</span>
        </div>
      )}

      {/* 4 Primary KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          tone="blue"
          label="Extracted Records"
          value={formatNumber(job.parsed_records)}
          subtext={`Out of ${formatNumber(job.total_records)} lines`}
        />
        <MetricCard
          tone="lavender"
          label="Parsing Coverage"
          value={formatCoverage(job.parsing_success_rate)}
          subtext={`${formatNumber(job.rejected_records)} rejected lines`}
        />
        <MetricCard
          tone="blue"
          label="Format & Parser"
          value={job.format_name || "unknown"}
          subtext={`v${job.parser_version ?? 1} · ${job.parser_reused ? "Reused Registry" : "Generated"}`}
        />
        <MetricCard
          tone="lavender"
          label="Duration & LLM Calls"
          value={formatDuration(job.duration_seconds)}
          subtext={`${job.llm_invocation_count} LLM discovery calls`}
        />
      </div>

      {/* Dynamic Discovered Attributes Strip */}
      {(discoveredFields.length > 0 || dynamicKeys.length > 0) && (
        <Card>
          <CardHeader>
            <CardTitle>Dynamic Schema Extensions</CardTitle>
            <CardDescription>
              Stored in attributes JSON and flattened inside Extended CSV downloads
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {discoveredFields.length > 0
              ? discoveredFields.map((df) => (
                  <Badge key={df.field_name} variant="teal" className="font-mono">
                    {df.field_name} ({df.data_type}
                    {df.unit ? ` · ${df.unit}` : ""})
                  </Badge>
                ))
              : dynamicKeys.map((k) => (
                  <Badge key={k} variant="teal" className="font-mono">
                    {k}
                  </Badge>
                ))}
          </CardContent>
        </Card>
      )}

      {/* Structured Log Table */}
      <Card>
        <CardHeader className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <CardTitle>Structured Log Records ({formatNumber(totalLogs)})</CardTitle>
            <CardDescription>
              Select any row to inspect raw log evidence side-by-side with canonical fields
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative w-56">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
              <Input
                value={search}
                onChange={(e) => {
                  setPage(1);
                  setSearch(e.target.value);
                }}
                placeholder="Search message, raw, IDs..."
                className="pl-8"
              />
            </div>
            <Select
              value={levelFilter}
              onChange={(e) => {
                setPage(1);
                setLevelFilter(e.target.value);
              }}
            >
              <option value="">All Severities</option>
              {["TRACE", "DEBUG", "INFO", "NOTICE", "WARNING", "ERROR", "CRITICAL", "UNKNOWN"].map(
                (lvl) => (
                  <option key={lvl} value={lvl}>
                    {lvl}
                  </option>
                )
              )}
            </Select>
            <Input
              value={serviceFilter}
              onChange={(e) => {
                setPage(1);
                setServiceFilter(e.target.value);
              }}
              placeholder="Filter service..."
              className="w-36"
            />
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setShowColPicker((v) => !v)}
            >
              <Columns3 className="h-3.5 w-3.5" />
              Columns ({visibleCols.length})
            </Button>
            {rejections.length > 0 && (
              <Button
                variant={showRejections ? "primary" : "secondary"}
                size="sm"
                onClick={() => setShowRejections((v) => !v)}
              >
                <FileWarning className="h-3.5 w-3.5" />
                {showRejections ? "Hide Rejects" : `Rejects (${job.rejected_records})`}
              </Button>
            )}
          </div>
        </CardHeader>

        <CardContent>
          {showColPicker && (
            <div className="mb-4 flex flex-wrap gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
              {ALL_SELECTABLE_COLUMNS.map((col) => (
                <button
                  key={col}
                  type="button"
                  onClick={() => toggleColumn(col)}
                  className={`rounded-md px-2 py-1 font-mono text-[11px] border cursor-pointer ${
                    visibleCols.includes(col)
                      ? "border-[var(--accent-primary)] bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                      : "border-[var(--border-subtle)] text-[var(--text-muted)]"
                  }`}
                >
                  {col}
                </button>
              ))}
            </div>
          )}

          {showRejections && (
            <div className="mb-5 rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] p-4">
              <div className="mb-2 text-xs font-semibold text-[var(--status-warning-fg)]">
                Rejected Records Preview ({rejections.length})
              </div>
              <div className="max-h-60 space-y-2 overflow-y-auto">
                {rejections.map((rej, i) => (
                  <div
                    key={i}
                    className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5 font-mono text-xs"
                  >
                    <div className="font-semibold text-[var(--status-warning-fg)]">
                      Line {rej.line_number}: {rej.reason}
                    </div>
                    <div className="mt-1 break-all text-[var(--text-primary)]">{rej.raw_log}</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <DataTable>
            <TableHeader>
              <TableRow>
                {visibleCols.map((col) => (
                  <TableHead key={col}>{col}</TableHead>
                ))}
                <TableHead className="text-right">Inspect</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {logs.map((row) => (
                <TableRow
                  key={row.log_id}
                  onClick={() => setSelectedRow(row)}
                  className="cursor-pointer"
                >
                  {visibleCols.map((col) => {
                    const val = (row as unknown as Record<string, unknown>)[col];
                    if (col === "level") {
                      return (
                        <TableCell key={col}>
                          <Badge variant={severityVariant(String(val || ""))}>
                            {String(val || "UNKNOWN")}
                          </Badge>
                        </TableCell>
                      );
                    }
                    if (col === "message") {
                      return (
                        <TableCell key={col} className="max-w-md truncate font-mono text-[11px]">
                          {String(val || "")}
                        </TableCell>
                      );
                    }
                    return (
                      <TableCell key={col} className="whitespace-nowrap font-mono text-[11px]">
                        {val !== null && val !== undefined && val !== "" ? (
                          String(val)
                        ) : (
                          <span className="text-[var(--text-muted)]">—</span>
                        )}
                      </TableCell>
                    );
                  })}
                  <TableCell className="text-right">
                    <Button variant="ghost" size="sm">
                      <Eye className="h-3.5 w-3.5" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </DataTable>

          <div className="mt-4 flex items-center justify-between text-xs text-[var(--text-secondary)]">
            <div className="tabular-nums">
              Page {page} of {totalPages} ({formatNumber(totalLogs)} rows)
            </div>
            <div className="flex gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                Next
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      <Modal
        open={Boolean(selectedRow)}
        onClose={() => setSelectedRow(null)}
        title="Raw vs Extracted Record"
        subtitle={
          selectedRow
            ? `${selectedRow.source_file}:${selectedRow.line_number} · log_id=${selectedRow.log_id}`
            : undefined
        }
        maxWidthClass="max-w-5xl"
      >
        {selectedRow && (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <div className="space-y-4">
              <div>
                <div className="mb-1.5 text-xs font-semibold">Original Raw Log Evidence</div>
                <pre className="whitespace-pre-wrap break-all rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5 font-mono text-xs">
                  {selectedRow.raw_log}
                </pre>
              </div>
              <div>
                <div className="mb-1.5 text-xs font-semibold">
                  Dynamic Attributes (`attributes`)
                </div>
                <pre className="overflow-x-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5 font-mono text-xs">
                  {JSON.stringify(selectedRow.attributes_parsed || {}, null, 2)}
                </pre>
              </div>
              <div>
                <div className="mb-1.5 text-xs font-semibold">Resource IDs</div>
                <pre className="overflow-x-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5 font-mono text-xs">
                  {JSON.stringify(selectedRow.resource_ids_parsed || [], null, 2)}
                </pre>
              </div>
            </div>

            <div>
              <div className="mb-1.5 text-xs font-semibold">28 Canonical Extracted Fields</div>
              <div className="max-h-[55vh] overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
                <DataTable>
                  <TableBody>
                    {Object.entries(selectedRow)
                      .filter(
                        ([k]) =>
                          ![
                            "raw_log",
                            "attributes",
                            "resource_ids",
                            "attributes_parsed",
                            "resource_ids_parsed",
                            "_event",
                          ].includes(k)
                      )
                      .map(([k, v]) => (
                        <TableRow key={k}>
                          <TableCell className="w-44 font-mono text-[11px] text-[var(--text-secondary)]">
                            {k}
                          </TableCell>
                          <TableCell className="break-all font-mono text-[11px]">
                            {v !== null && v !== undefined && v !== "" ? (
                              String(v)
                            ) : (
                              <span className="text-[var(--text-muted)]">null</span>
                            )}
                          </TableCell>
                        </TableRow>
                      ))}
                  </TableBody>
                </DataTable>
              </div>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
