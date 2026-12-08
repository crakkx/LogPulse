"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, BarChart3, Download, FileSearch, RefreshCw, Search } from "lucide-react";
import { api } from "@/lib/api";
import {
  formatBytes,
  formatCoverage,
  formatDateTime,
  formatDuration,
  formatNumber,
} from "@/lib/utils";
import type { ProcessingJob } from "@/types";
import { Badge, statusVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/input";
import {
  DataTable,
  ErrorBanner,
  LoadingState,
  PageHeader,
  StatusIndicator,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";

export default function ProcessingHistoryPage() {
  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 20;
  const [statusFilter, setStatusFilter] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listJobs(page, pageSize, statusFilter || undefined);
      setJobs(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load processing history");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    api
      .listJobs(page, pageSize, statusFilter || undefined)
      .then((res) => {
        if (!cancelled) {
          setJobs(res.items);
          setTotal(res.total);
          setError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load processing history");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [page, statusFilter]);

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const filteredJobs = jobs.filter((j) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return (
      (j.original_filename || "").toLowerCase().includes(q) ||
      j.run_id.toLowerCase().includes(q) ||
      (j.format_name || "").toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Processing History"
        description="Audit trail of uploaded logs, parser reuse, coverage percentages, drift warnings, and generated artifacts."
        actions={
          <>
            <div className="relative w-48">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter file or run..."
                className="pl-8"
              />
            </div>
            <Select
              value={statusFilter}
              onChange={(e) => {
                setPage(1);
                setStatusFilter(e.target.value);
              }}
            >
              <option value="">All Job Statuses</option>
              <option value="completed">Completed</option>
              <option value="completed_with_warnings">Drift Warnings</option>
              <option value="failed">Failed</option>
              <option value="queued">Queued / Running</option>
            </Select>
            <Button variant="secondary" size="sm" onClick={load} disabled={loading}>
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </Button>
          </>
        }
      />

      {error && <ErrorBanner message={error} />}

      {loading && jobs.length === 0 ? (
        <LoadingState rows={3} />
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>Jobs ({formatNumber(total)})</CardTitle>
            <CardDescription>
              Open extraction tables, explore metrics, or download canonical/extended CSV artifacts
            </CardDescription>
          </CardHeader>
          <CardContent>
            <DataTable>
              <TableHeader>
                <TableRow>
                  <TableHead>File & Run</TableHead>
                  <TableHead>Format</TableHead>
                  <TableHead>Parser</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Coverage</TableHead>
                  <TableHead>Duration / LLM</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead className="text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredJobs.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={8} className="py-10 text-center text-[var(--text-muted)]">
                      No processing jobs match the active filter.
                    </TableCell>
                  </TableRow>
                ) : (
                  filteredJobs.map((job) => (
                    <TableRow key={job.id}>
                      <TableCell className="max-w-[175px]">
                        <div className="truncate font-medium text-[var(--text-primary)]">
                          {job.original_filename || "unknown"}
                        </div>
                        <div className="truncate text-[11px] text-[var(--text-muted)]">
                          {job.run_id} · {formatBytes(job.file_size)}
                        </div>
                      </TableCell>
                      <TableCell>
                        {job.format_name ? (
                          <Badge variant="default">{job.format_name}</Badge>
                        ) : (
                          <span className="text-[var(--text-muted)]">—</span>
                        )}
                      </TableCell>
                      <TableCell>
                        {job.parser_version ? (
                          <div className="flex items-center gap-1 whitespace-nowrap">
                            <span className="tabular-nums">v{job.parser_version}</span>
                            <Badge variant={job.parser_reused ? "default" : "teal"}>
                              {job.parser_reused ? "Reused" : "LLM"}
                            </Badge>
                          </div>
                        ) : (
                          <span className="text-[var(--text-muted)]">—</span>
                        )}
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-1">
                          <Badge variant={statusVariant(job.status)}>
                            <StatusIndicator status={job.status} />
                          </Badge>
                          {job.format_drift_detected && (
                            <span title={job.error_message || "Format drift detected"}>
                              <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
                            </span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="whitespace-nowrap">
                        <div className="tabular-nums font-medium">
                          {formatCoverage(job.parsing_success_rate)}
                        </div>
                        <div className="text-[11px] tabular-nums text-[var(--text-muted)]">
                          {formatNumber(job.parsed_records)} / {formatNumber(job.total_records)}
                        </div>
                      </TableCell>
                      <TableCell className="tabular-nums whitespace-nowrap">
                        {formatDuration(job.duration_seconds)} · {job.llm_invocation_count}
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-[11px] text-[var(--text-secondary)]">
                        {formatDateTime(job.created_at)}
                      </TableCell>
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-1">
                          {job.output_csv_path && (
                            <>
                              <Link href={`/results/${job.id}`} title="Log Explorer">
                                <Button variant="ghost" size="sm">
                                  <FileSearch className="h-3.5 w-3.5" />
                                </Button>
                              </Link>
                              <Link href={`/explore?jobId=${job.id}`} title="Dataset Exploration">
                                <Button variant="ghost" size="sm">
                                  <BarChart3 className="h-3.5 w-3.5" />
                                </Button>
                              </Link>
                              <a
                                href={api.getDownloadCsvUrl(job.id, "extended")}
                                download
                                title="Download Extended CSV"
                              >
                                <Button variant="ghost" size="sm">
                                  <Download className="h-3.5 w-3.5" />
                                </Button>
                              </a>
                            </>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </DataTable>

            <div className="mt-4 flex items-center justify-between text-xs text-[var(--text-secondary)]">
              <div className="tabular-nums">
                Page {page} of {totalPages}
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
      )}
    </div>
  );
}
