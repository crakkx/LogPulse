"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileText,
  Info,
  Play,
  RefreshCw,
  StopCircle,
  Workflow,
  Wrench,
} from "lucide-react";
import { api } from "@/lib/api";
import { Badge, statusVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/input";
import { EmptyState, ErrorBanner, LoadingState, PageHeader } from "@/components/ui/primitives";
import { formatDateTime } from "@/lib/utils";
import type { AnalysisRun, ProcessingJob, UploadItem } from "@/types";

export default function AnalysisControlCenterPage() {
  const router = useRouter();
  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [uploads, setUploads] = useState<UploadItem[]>([]);
  const [runs, setRuns] = useState<AnalysisRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [launching, setLaunching] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [sourceMode, setSourceMode] = useState<"job" | "upload" | "reuse">("job");
  const [investigationMode, setInvestigationMode] = useState<"day2" | "replay" | "day1">("day2");
  const [selectedJobId, setSelectedJobId] = useState("");
  const [selectedUploadId, setSelectedUploadId] = useState("");
  const [selectedSourceRunId, setSelectedSourceRunId] = useState("");
  const [cutoffTimestamp, setCutoffTimestamp] = useState("");
  const [customRunId, setCustomRunId] = useState("");
  const [baselineRunId, setBaselineRunId] = useState("");
  const [windowInput, setWindowInput] = useState("60, 300");
  const [useLlm, setUseLlm] = useState(true);
  const [enableIforest, setEnableIforest] = useState(true);
  const [enableSeq, setEnableSeq] = useState(true);
  const [maxReinvestigations, setMaxReinvestigations] = useState(2);

  const fetchAll = async () => {
    const [jobsRes, uploadsRes, runsRes] = await Promise.all([
      api.listJobs(1, 30, "completed"),
      api.listUploads(1, 30),
      api.listAnalysisRuns(30),
    ]);
    return { jobsRes, uploadsRes, runsRes };
  };

  const loadAll = async () => {
    try {
      const { jobsRes, uploadsRes, runsRes } = await fetchAll();
      setJobs(jobsRes.items);
      setUploads(uploadsRes.items);
      setRuns(runsRes);
      setSelectedJobId((prev) => prev || (jobsRes.items[0]?.id ?? ""));
      setSelectedUploadId((prev) => prev || (uploadsRes.items[0]?.id ?? ""));
      setSelectedSourceRunId((prev) => prev || (runsRes.find((r) => r.verified_anomalies >= 0 && r.status.startsWith("completed"))?.id ?? runsRes[0]?.id ?? ""));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load control center data");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    fetchAll()
      .then(({ jobsRes, uploadsRes, runsRes }) => {
        if (!cancelled) {
          setJobs(jobsRes.items);
          setUploads(uploadsRes.items);
          setRuns(runsRes);
          setSelectedJobId((prev) => prev || (jobsRes.items[0]?.id ?? ""));
          setSelectedUploadId((prev) => prev || (uploadsRes.items[0]?.id ?? ""));
          setSelectedSourceRunId((prev) => prev || (runsRes.find((r) => r.status.startsWith("completed"))?.id ?? runsRes[0]?.id ?? ""));
          setError(null);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load data");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const hasActive = runs.some(
      (r) =>
        !["completed", "completed_with_limitations", "requires_review", "failed", "cancelled"].includes(
          r.status
        )
    );
    if (!hasActive) return;
    const id = setInterval(() => {
      void api.listAnalysisRuns(30).then(setRuns).catch(() => {});
    }, 2500);
    return () => clearInterval(id);
  }, [runs]);

  const handleLaunch = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (sourceMode === "job" && !selectedJobId) {
      setError("Select a completed Processing Job first, or switch source tab.");
      return;
    }
    if (sourceMode === "upload" && !selectedUploadId) {
      setError("Select an uploaded log file first.");
      return;
    }
    if (sourceMode === "reuse" && !selectedSourceRunId) {
      setError("Select an existing completed Analysis Run to reuse Day 1 artifacts.");
      return;
    }
    if (investigationMode === "replay" && !cutoffTimestamp.trim()) {
      setError("Provide a cutoff ISO timestamp (e.g. 2017-05-16T06:10:00) for historical replay.");
      return;
    }

    const parsedWindows = windowInput
      .split(",")
      .map((s) => parseInt(s.trim(), 10))
      .filter((n) => !Number.isNaN(n) && n >= 10);

    setLaunching(true);
    try {
      const common = {
        processing_job_id: sourceMode === "job" ? selectedJobId : undefined,
        uploaded_file_id: sourceMode === "upload" ? selectedUploadId : undefined,
        source_analysis_run_id: sourceMode === "reuse" ? selectedSourceRunId : undefined,
        run_id: customRunId.trim() || undefined,
        baseline_run_id: baselineRunId.trim() || undefined,
        window_seconds: parsedWindows.length ? parsedWindows : [60, 300],
        use_llm_classification: useLlm,
        enable_isolation_forest: enableIforest,
        enable_sequence_analysis: enableSeq,
        max_reinvestigations: maxReinvestigations,
      };
      const created =
        investigationMode === "day1"
          ? await api.startAnalysisRun(common)
          : await api.startInvestigation({
              ...common,
              investigation_mode: investigationMode,
              enable_day2: true,
              cutoff_timestamp: investigationMode === "replay" ? cutoffTimestamp.trim() : undefined,
            });
      await loadAll();
      router.push(`/analysis/orchestration?runId=${encodeURIComponent(created.id)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to launch analysis run");
    } finally {
      setLaunching(false);
    }
  };

  const handleCancel = async (id: string) => {
    try {
      await api.cancelAnalysisRun(id);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cancel request failed");
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Analysis & Investigation Runs"
        description="Launch unified Day 1 + Day 2 multi-agent investigations, artifact reuse runs, or timestamp-isolated replay."
        badge={<Badge variant="teal">Day 1 + Day 2 Orchestrator</Badge>}
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={() => void loadAll()}>
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
            <Link href="/upload">
              <Button variant="outline" size="sm">
                Upload Logs
              </Button>
            </Link>
          </>
        }
      />

      <div className="flex items-start gap-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--kpi-lavender)] px-4 py-3 text-xs text-[var(--text-primary)]">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
        <span>
          <strong>Unified Pipeline:</strong> Runs Day 1 semantic & ML anomaly detection plus Day 2
          event correlation, backtested forecasting, safety-gated recommendations, and independent verification.
        </span>
      </div>

      {error && <ErrorBanner message={error} />}

      <div className="grid gap-6 lg:grid-cols-12">
        <Card className="lg:col-span-5">
          <CardHeader>
            <CardTitle>New Investigation</CardTitle>
            <CardDescription>
              Supervisor selects applicable specialists and dispatches independent branches concurrently.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleLaunch} className="space-y-4">
              <div className="grid grid-cols-3 gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-1">
                <button
                  type="button"
                  onClick={() => setInvestigationMode("day2")}
                  className={`rounded-md py-1.5 text-xs transition-colors cursor-pointer ${
                    investigationMode === "day2"
                      ? "bg-[var(--kpi-blue)] font-medium text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)]"
                  }`}
                >
                  Full Day 2
                </button>
                <button
                  type="button"
                  onClick={() => setInvestigationMode("replay")}
                  className={`rounded-md py-1.5 text-xs transition-colors cursor-pointer ${
                    investigationMode === "replay"
                      ? "bg-[var(--kpi-blue)] font-medium text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)]"
                  }`}
                >
                  Replay
                </button>
                <button
                  type="button"
                  onClick={() => setInvestigationMode("day1")}
                  className={`rounded-md py-1.5 text-xs transition-colors cursor-pointer ${
                    investigationMode === "day1"
                      ? "bg-[var(--kpi-blue)] font-medium text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)]"
                  }`}
                >
                  Day 1 Only
                </button>
              </div>

              <div className="grid grid-cols-3 gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-1">
                <button
                  type="button"
                  onClick={() => setSourceMode("job")}
                  className={`rounded-md py-1.5 text-xs transition-colors cursor-pointer ${
                    sourceMode === "job"
                      ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)]"
                  }`}
                >
                  Extracted Job
                </button>
                <button
                  type="button"
                  onClick={() => setSourceMode("reuse")}
                  className={`rounded-md py-1.5 text-xs transition-colors cursor-pointer ${
                    sourceMode === "reuse"
                      ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)]"
                  }`}
                >
                  Reuse Run
                </button>
                <button
                  type="button"
                  onClick={() => setSourceMode("upload")}
                  className={`rounded-md py-1.5 text-xs transition-colors cursor-pointer ${
                    sourceMode === "upload"
                      ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)]"
                  }`}
                >
                  Raw Upload
                </button>
              </div>

              {sourceMode === "job" ? (
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-[var(--text-secondary)]">
                    Completed Extraction Job
                  </label>
                  <Select
                    value={selectedJobId}
                    onChange={(e) => setSelectedJobId(e.target.value)}
                    className="w-full"
                  >
                    {jobs.length === 0 && (
                      <option value="">No completed jobs — switch source</option>
                    )}
                    {jobs.map((j) => (
                      <option key={j.id} value={j.id}>
                        {j.original_filename || j.format_name || j.run_id} (
                        {j.parsed_records.toLocaleString()} rows)
                      </option>
                    ))}
                  </Select>
                </div>
              ) : sourceMode === "reuse" ? (
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-[var(--text-secondary)]">
                    Reuse Existing Analysis Run (Skips Re-Ingestion & Day 1 Mining)
                  </label>
                  <Select
                    value={selectedSourceRunId}
                    onChange={(e) => setSelectedSourceRunId(e.target.value)}
                    className="w-full"
                  >
                    {runs.length === 0 && <option value="">No completed runs available</option>}
                    {runs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.dataset} / {r.run_id} ({r.verified_anomalies} anomalies)
                      </option>
                    ))}
                  </Select>
                </div>
              ) : (
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-[var(--text-secondary)]">
                    Uploaded Raw Log File
                  </label>
                  <Select
                    value={selectedUploadId}
                    onChange={(e) => setSelectedUploadId(e.target.value)}
                    className="w-full"
                  >
                    {uploads.length === 0 && <option value="">No uploads available</option>}
                    {uploads.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.original_filename} ({u.detected_format || "unclassified"})
                      </option>
                    ))}
                  </Select>
                </div>
              )}

              {investigationMode === "replay" && (
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-[var(--text-secondary)]">
                    Replay Cutoff Timestamp (Hides Future Logs)
                  </label>
                  <Input
                    value={cutoffTimestamp}
                    onChange={(e) => setCutoffTimestamp(e.target.value)}
                    placeholder="e.g. 2017-05-16T06:10:00"
                  />
                </div>
              )}

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-[var(--text-secondary)]">
                    Run Label
                  </label>
                  <Input
                    value={customRunId}
                    onChange={(e) => setCustomRunId(e.target.value)}
                    placeholder="e.g. openstack_day1"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-[var(--text-secondary)]">
                    Baseline Run ID
                  </label>
                  <Input
                    value={baselineRunId}
                    onChange={(e) => setBaselineRunId(e.target.value)}
                    placeholder="Optional clean baseline"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-[var(--text-secondary)]">
                    Window Sizes (sec)
                  </label>
                  <Input
                    value={windowInput}
                    onChange={(e) => setWindowInput(e.target.value)}
                    placeholder="60, 300"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-[var(--text-secondary)]">
                    Max Retries / Agent
                  </label>
                  <Input
                    type="number"
                    min={0}
                    max={4}
                    value={maxReinvestigations}
                    onChange={(e) => setMaxReinvestigations(Number(e.target.value) || 0)}
                  />
                </div>
              </div>

              <div className="space-y-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-xs">
                <label className="flex items-center justify-between cursor-pointer">
                  <span>Cached LLM Classification & Planning</span>
                  <input
                    type="checkbox"
                    checked={useLlm}
                    onChange={(e) => setUseLlm(e.target.checked)}
                    className="h-3.5 w-3.5 accent-[var(--accent-primary)]"
                  />
                </label>
                <label className="flex items-center justify-between cursor-pointer">
                  <span>Isolation Forest Multivariate Detector</span>
                  <input
                    type="checkbox"
                    checked={enableIforest}
                    onChange={(e) => setEnableIforest(e.target.checked)}
                    className="h-3.5 w-3.5 accent-[var(--accent-primary)]"
                  />
                </label>
                <label className="flex items-center justify-between cursor-pointer">
                  <span>Intra-Service Sequence Analysis</span>
                  <input
                    type="checkbox"
                    checked={enableSeq}
                    onChange={(e) => setEnableSeq(e.target.checked)}
                    className="h-3.5 w-3.5 accent-[var(--accent-primary)]"
                  />
                </label>
              </div>

              <Button type="submit" className="w-full" disabled={launching || loading}>
                <Play className="h-3.5 w-3.5" />
                {launching ? "Starting Workflow..." : "Start Analysis Run"}
              </Button>
            </form>
          </CardContent>
        </Card>

        <Card className="lg:col-span-7">
          <CardHeader>
            <CardTitle>Analysis Run History ({runs.length})</CardTitle>
            <CardDescription>
              Open any run to inspect its workflow execution graph, verified anomalies, or Day 1 report.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {loading ? (
              <LoadingState rows={3} />
            ) : runs.length === 0 ? (
              <EmptyState
                icon={Workflow}
                title="No analysis runs executed yet"
                description="Select a completed ingestion job or uploaded log file on the left to start your first multi-agent run."
              />
            ) : (
              <div className="divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
                {runs.map((r) => {
                  const isActive = ![
                    "completed",
                    "completed_with_limitations",
                    "requires_review",
                    "failed",
                    "cancelled",
                  ].includes(r.status);
                  return (
                    <div key={r.id} className="p-4 space-y-2.5">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-semibold">{r.dataset}</span>
                            <span className="font-mono text-xs text-[var(--text-secondary)]">
                              {r.run_id}
                            </span>
                            <Badge variant={statusVariant(r.status)}>{r.status}</Badge>
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-3 text-[11px] text-[var(--text-muted)]">
                            <span className="inline-flex items-center gap-1">
                              <Clock className="h-3 w-3" />
                              {formatDateTime(r.created_at)}
                            </span>
                            <span>
                              Phase:{" "}
                              <strong className="text-[var(--text-primary)]">{r.current_phase}</strong>
                            </span>
                            {r.duration_seconds !== null && (
                              <span className="tabular-nums">{r.duration_seconds}s</span>
                            )}
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5">
                          {isActive && (
                            <Button
                              variant="danger"
                              size="sm"
                              onClick={() => void handleCancel(r.id)}
                            >
                              <StopCircle className="h-3 w-3" />
                              Cancel
                            </Button>
                          )}
                          <Link href={`/analysis/orchestration?runId=${encodeURIComponent(r.id)}`}>
                            <Button variant="secondary" size="sm">
                              <Workflow className="h-3.5 w-3.5" />
                              Graph
                            </Button>
                          </Link>
                          <Link href={`/analysis/anomalies?runId=${encodeURIComponent(r.id)}`}>
                            <Button variant="secondary" size="sm">
                              <AlertTriangle className="h-3.5 w-3.5" />
                              Anomalies
                            </Button>
                          </Link>
                          <Link href={`/analysis/correlations?runId=${encodeURIComponent(r.id)}`}>
                            <Button variant="secondary" size="sm">
                              Incidents ({r.correlated_incidents ?? 0})
                            </Button>
                          </Link>
                          <Link href={`/analysis/advisor?runId=${encodeURIComponent(r.id)}`}>
                            <Button variant="outline" size="sm">
                              Advisor
                            </Button>
                          </Link>
                          <Link href={`/analysis/summary?runId=${encodeURIComponent(r.id)}`}>
                            <Button variant="ghost" size="sm">
                              <FileText className="h-3.5 w-3.5" />
                              Report
                            </Button>
                          </Link>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-4 text-[11px] text-[var(--text-secondary)]">
                        <span className="inline-flex items-center gap-1 tabular-nums">
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                          Verified: <strong className="text-[var(--text-primary)]">{r.verified_anomalies}</strong>
                        </span>
                        <span className="tabular-nums">
                          Incidents: <strong className="text-[var(--text-primary)]">{r.correlated_incidents ?? 0}</strong>
                        </span>
                        <span className="tabular-nums">
                          Risks: <strong className="text-[var(--text-primary)]">{r.predicted_risks ?? 0}</strong>
                        </span>
                        <span className="tabular-nums">
                          Recs: <strong className="text-[var(--text-primary)]">{r.recommendations_count ?? 0}</strong>
                        </span>
                        <span className="tabular-nums">
                          Mode: <strong className="text-[var(--text-primary)]">{r.investigation_mode || "day1"}</strong>
                        </span>
                        <span className="inline-flex items-center gap-1 tabular-nums">
                          <Wrench className="h-3 w-3" />
                          Tool calls: <strong className="text-[var(--text-primary)]">{r.tool_call_count}</strong>
                        </span>
                        <span className="tabular-nums">
                          LLM calls: <strong className="text-[var(--text-primary)]">{r.llm_call_count}</strong>
                        </span>
                      </div>

                      {r.error_message && <ErrorBanner message={r.error_message} />}
                    </div>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
