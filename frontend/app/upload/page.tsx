"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FileUp,
  Loader2,
  RotateCcw,
  UploadCloud,
} from "lucide-react";
import { api } from "@/lib/api";
import { formatBytes, formatCoverage, formatDuration, formatNumber } from "@/lib/utils";
import type { ParserVersion, ProcessingJob } from "@/types";
import { Badge, statusVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/input";
import { ErrorBanner, PageHeader, StatusIndicator } from "@/components/ui/primitives";

const PIPELINE_STAGES = [
  { key: "upload", label: "Upload" },
  { key: "sampling", label: "Sampling" },
  { key: "format_detection", label: "Format Detection" },
  { key: "existing_parser_lookup", label: "Registry Lookup" },
  { key: "llm_discovery", label: "LLM Rule Discovery" },
  { key: "rule_validation", label: "Validation" },
  { key: "full_extraction", label: "Extraction" },
  { key: "dataset_exploration", label: "Exploration" },
  { key: "completed", label: "Complete" },
];

function computeStageIndex(job: ProcessingJob | null, uploadDone: boolean): number {
  if (!job) return uploadDone ? 1 : 0;
  const st = job.status;
  const stage = job.current_stage;
  if (st === "completed" || st === "completed_with_warnings") return 8;
  if (stage === "dataset_exploration" || st === "exploring") return 7;
  if (stage === "full_extraction" || st === "extracting") return 6;
  if (stage === "rule_validation" || stage === "existing_parser_matched" || st === "validating_parser")
    return 5;
  if (stage === "llm_discovery" || stage === "discovering_parser") return 4;
  if (stage === "format_detection" || st === "detecting_format") return 2;
  if (stage === "sampling" || st === "sampling") return 1;
  return 0;
}

export default function UploadAndExtractPage() {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [runId, setRunId] = useState("");
  const [manualParserId, setManualParserId] = useState("");
  const [forceRediscover, setForceRediscover] = useState(false);
  const [parsers, setParsers] = useState<ParserVersion[]>([]);

  const [uploadPct, setUploadPct] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [uploadedFileId, setUploadedFileId] = useState<string | null>(null);
  const [duplicateFileId, setDuplicateFileId] = useState<string | null>(null);

  const [job, setJob] = useState<ProcessingJob | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listParsers().then(setParsers).catch(() => {});
  }, []);

  const jobId = job?.id;
  const jobStatus = job?.status;

  useEffect(() => {
    if (!jobId || !jobStatus) return;
    if (["completed", "completed_with_warnings", "failed"].includes(jobStatus)) return;

    const es = new EventSource(api.getJobEventsUrl(jobId));
    es.onmessage = (ev) => {
      try {
        const updated = JSON.parse(ev.data) as ProcessingJob;
        setJob(updated);
        if (["completed", "completed_with_warnings", "failed"].includes(updated.status)) {
          es.close();
        }
      } catch {
        // ignore parse errors
      }
    };
    es.onerror = () => es.close();

    const poll = setInterval(async () => {
      try {
        const fresh = await api.getJob(jobId);
        setJob(fresh);
        if (["completed", "completed_with_warnings", "failed"].includes(fresh.status)) {
          clearInterval(poll);
        }
      } catch {
        // ignore transient poll errors
      }
    }, 1500);

    return () => {
      es.close();
      clearInterval(poll);
    };
  }, [jobId, jobStatus]);

  const handleFileSelect = (file: File | null) => {
    if (!file) return;
    setSelectedFile(file);
    setError(null);
    setJob(null);
    setUploadedFileId(null);
    setDuplicateFileId(null);
    setUploadPct(0);
    if (!runId) {
      setRunId(file.name.replace(/\.[^.]+$/, ""));
    }
  };

  const handleStart = async () => {
    if (!selectedFile) return;
    setError(null);
    setUploading(true);
    setUploadPct(0);
    setJob(null);

    try {
      const uploadRes = await api.uploadFileWithProgress(
        selectedFile,
        {
          autoProcess: false,
          runId: runId || undefined,
          parserVersionId: manualParserId || undefined,
        },
        (pct) => setUploadPct(pct)
      );
      setUploadedFileId(uploadRes.id);
      setDuplicateFileId(uploadRes.duplicate_of_file_id || null);
      setUploading(false);

      const startedJob = await api.triggerProcess(uploadRes.id, {
        run_id: runId || undefined,
        parser_version_id: manualParserId || undefined,
        force_rediscover: forceRediscover,
      });
      setJob(startedJob);
    } catch (err) {
      setUploading(false);
      setError(err instanceof Error ? err.message : "Upload or processing failed");
    }
  };

  const handleRetry = async () => {
    if (!uploadedFileId) return;
    setError(null);
    try {
      const retried = await api.triggerProcess(uploadedFileId, {
        run_id: runId || undefined,
        parser_version_id: manualParserId || undefined,
        force_rediscover: forceRediscover,
      });
      setJob(retried);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retry failed");
    }
  };

  const activeStageIdx = useMemo(
    () => computeStageIndex(job, Boolean(uploadedFileId)),
    [job, uploadedFileId]
  );

  const isTerminal = job && ["completed", "completed_with_warnings", "failed"].includes(job.status);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Upload Logs"
        description="Deterministic parser lookup with held-out LLM rule discovery on unrecognized log structures."
      />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Upload Form */}
        <Card className="lg:col-span-7">
          <CardHeader>
            <CardTitle>Log File & Configuration</CardTitle>
            <CardDescription>
              Select `.log`, `.txt`, `.jsonl`, `.ndjson`, or `.json` logs
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragActive(true);
              }}
              onDragLeave={() => setDragActive(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragActive(false);
                handleFileSelect(e.dataTransfer.files?.[0] || null);
              }}
              onClick={() => fileInputRef.current?.click()}
              className={`flex flex-col items-center justify-center rounded-xl border border-dashed px-6 py-7 text-center transition-colors cursor-pointer ${
                dragActive
                  ? "border-[var(--accent-primary)] bg-[var(--kpi-blue)]"
                  : "border-[var(--border-strong)] bg-[var(--bg-canvas)] hover:bg-[var(--bg-muted)]"
              }`}
            >
              <input
                ref={fileInputRef}
                type="file"
                className="hidden"
                accept=".log,.txt,.jsonl,.ndjson,.json,.out"
                onChange={(e) => handleFileSelect(e.target.files?.[0] || null)}
              />
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[var(--kpi-lavender)] text-[var(--text-primary)]">
                <FileUp className="h-4 w-4" strokeWidth={1.75} />
              </div>
              {selectedFile ? (
                <div className="mt-2.5 space-y-0.5">
                  <div className="text-xs font-semibold text-[var(--text-primary)]">
                    {selectedFile.name}
                  </div>
                  <div className="text-[11px] text-[var(--text-secondary)]">
                    {formatBytes(selectedFile.size)} · Click to replace
                  </div>
                </div>
              ) : (
                <div className="mt-2.5 space-y-0.5">
                  <div className="text-xs font-medium text-[var(--text-primary)]">
                    Drop a raw log file here, or click to browse
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Streamed safely to local raw storage for full evidence provenance
                  </div>
                </div>
              )}
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-[11px] font-medium text-[var(--text-secondary)]">
                  Run Identifier
                </label>
                <Input
                  value={runId}
                  onChange={(e) => setRunId(e.target.value)}
                  placeholder="Optional run label"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-[11px] font-medium text-[var(--text-secondary)]">
                  Parser Strategy
                </label>
                <Select
                  className="w-full"
                  value={manualParserId}
                  onChange={(e) => setManualParserId(e.target.value)}
                >
                  <option value="">Automatic Format Detection</option>
                  {parsers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.format_name} (v{p.version} · {p.generation_source})
                    </option>
                  ))}
                </Select>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer">
                <input
                  type="checkbox"
                  checked={forceRediscover}
                  onChange={(e) => setForceRediscover(e.target.checked)}
                  className="h-3.5 w-3.5 rounded accent-[var(--accent-primary)]"
                />
                Force LLM rule rediscovery
              </label>

              <Button
                onClick={handleStart}
                disabled={!selectedFile || uploading || Boolean(job && !isTerminal)}
              >
                {uploading ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Uploading ({uploadPct}%)
                  </>
                ) : job && !isTerminal ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Processing...
                  </>
                ) : (
                  <>
                    <UploadCloud className="h-3.5 w-3.5" />
                    Upload & Extract
                  </>
                )}
              </Button>
            </div>

            {uploading && (
              <div className="space-y-1.5">
                <div className="flex justify-between text-[11px] text-[var(--text-secondary)]">
                  <span>Uploading file...</span>
                  <span className="tabular-nums">{uploadPct}%</span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-muted)]">
                  <div
                    className="h-full rounded-full bg-[var(--accent-primary)] transition-all"
                    style={{ width: `${uploadPct}%` }}
                  />
                </div>
              </div>
            )}

            {duplicateFileId && (
              <div className="rounded-xl border border-[var(--status-info-border)] bg-[var(--status-info-bg)] px-3.5 py-2.5 text-xs text-[var(--status-info-fg)]">
                Identical file hash detected. Format lookup will reuse the stored parser configuration.
              </div>
            )}

            {error && (
              <ErrorBanner
                message={error}
                action={
                  uploadedFileId ? (
                    <Button variant="danger" size="sm" onClick={handleRetry}>
                      <RotateCcw className="h-3 w-3" />
                      Retry
                    </Button>
                  ) : undefined
                }
              />
            )}
          </CardContent>
        </Card>

        {/* Execution Telemetry */}
        <Card className="lg:col-span-5">
          <CardHeader>
            <CardTitle>Ingestion Telemetry</CardTitle>
            <CardDescription>Live parser detection, coverage, and discovery status</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            {!job ? (
              <div className="rounded-xl border border-dashed border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-6 text-center text-[var(--text-muted)]">
                Start an upload to track parsing, validation, and extraction telemetry.
              </div>
            ) : (
              <>
                <div className="flex items-center justify-between">
                  <span className="text-[var(--text-secondary)]">Job Status</span>
                  <Badge variant={statusVariant(job.status)}>{job.status}</Badge>
                </div>

                <div>
                  <div className="mb-1 flex justify-between text-[11px] text-[var(--text-secondary)]">
                    <span>Progress</span>
                    <span className="font-medium tabular-nums text-[var(--text-primary)]">
                      {job.progress.toFixed(0)}%
                    </span>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-muted)]">
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${
                        job.status === "failed"
                          ? "bg-rose-500"
                          : job.status === "completed_with_warnings"
                          ? "bg-amber-500"
                          : "bg-[var(--accent-primary)]"
                      }`}
                      style={{ width: `${Math.max(4, job.progress)}%` }}
                    />
                  </div>
                </div>

                <div className="divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3.5">
                  <div className="flex justify-between py-2">
                    <span className="text-[var(--text-secondary)]">Format</span>
                    <span className="font-medium">{job.format_name || "Scanning..."}</span>
                  </div>
                  <div className="flex justify-between py-2">
                    <span className="text-[var(--text-secondary)]">Parser Source</span>
                    <span className="font-medium">
                      {job.parser_reused
                        ? "Reused Registry"
                        : job.llm_invocation_count > 0
                        ? "LLM Discovered"
                        : "Evaluating"}
                    </span>
                  </div>
                  <div className="flex justify-between py-2">
                    <span className="text-[var(--text-secondary)]">Extracted / Total</span>
                    <span className="tabular-nums">
                      {formatNumber(job.parsed_records)} / {formatNumber(job.total_records)}
                    </span>
                  </div>
                  <div className="flex justify-between py-2">
                    <span className="text-[var(--text-secondary)]">Coverage</span>
                    <span className="tabular-nums">
                      {formatCoverage(job.parsing_success_rate)}
                    </span>
                  </div>
                  <div className="flex justify-between py-2">
                    <span className="text-[var(--text-secondary)]">LLM Calls / Duration</span>
                    <span className="tabular-nums">
                      {job.llm_invocation_count} · {formatDuration(job.duration_seconds)}
                    </span>
                  </div>
                </div>

                {job.format_drift_detected && job.error_message && (
                  <div className="flex items-start gap-2 rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] p-3 text-[var(--status-warning-fg)]">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>{job.error_message}</span>
                  </div>
                )}

                {job.status === "failed" && job.error_message && (
                  <ErrorBanner
                    message={job.error_message}
                    action={
                      <Button variant="danger" size="sm" onClick={handleRetry}>
                        <RotateCcw className="h-3 w-3" />
                        Retry
                      </Button>
                    }
                  />
                )}

                {job.output_csv_path && (
                  <div className="grid grid-cols-2 gap-2 pt-1">
                    <Link href={`/results/${job.id}`}>
                      <Button className="w-full" size="sm">
                        Results <ArrowRight className="h-3.5 w-3.5" />
                      </Button>
                    </Link>
                    <Link href={`/explore?jobId=${job.id}`}>
                      <Button variant="secondary" className="w-full" size="sm">
                        Explore Dataset
                      </Button>
                    </Link>
                  </div>
                )}
              </>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Compact Stage Timeline */}
      <Card>
        <CardHeader>
          <CardTitle>Pipeline Stages</CardTitle>
          <CardDescription>Deterministic progression from upload to exploration output</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-9">
            {PIPELINE_STAGES.map((st, idx) => {
              const skippedLlm =
                st.key === "llm_discovery" && job?.parser_reused && activeStageIdx > 4;
              const isDone =
                job &&
                (["completed", "completed_with_warnings"].includes(job.status) ||
                  idx < activeStageIdx);
              const isCurrent = job && !isTerminal && idx === activeStageIdx;
              const isFailedHere = job?.status === "failed" && idx === activeStageIdx;

              return (
                <div
                  key={st.key}
                  className={`rounded-xl border p-3 transition-colors ${
                    skippedLlm
                      ? "border-[var(--border-subtle)] bg-[var(--bg-canvas)] opacity-60"
                      : isFailedHere
                      ? "border-[var(--status-error-border)] bg-[var(--status-error-bg)]"
                      : isCurrent
                      ? "border-[var(--accent-soft)] bg-[var(--kpi-blue)]"
                      : isDone
                      ? "border-[var(--status-success-border)] bg-[var(--status-success-bg)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)]"
                  }`}
                >
                  <div className="flex items-center justify-between text-[10px] font-medium tabular-nums text-[var(--text-muted)]">
                    <span>0{idx + 1}</span>
                    {isDone && !skippedLlm && <CheckCircle2 className="h-3 w-3 text-emerald-600" />}
                  </div>
                  <div className="mt-1 text-[11px] font-medium text-[var(--text-primary)] leading-tight">
                    {st.label}
                  </div>
                  <div className="mt-1.5">
                    <StatusIndicator
                      status={
                        skippedLlm
                          ? "skipped"
                          : isFailedHere
                          ? "failed"
                          : isCurrent
                          ? "running"
                          : isDone
                          ? "completed"
                          : "pending"
                      }
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
