"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { CheckCircle2, Circle, Loader2, UploadCloud, XCircle } from "lucide-react";
import { api } from "@/lib/api";
import { day2Fetch } from "@/lib/day2";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorBanner, MetricCard, PageHeader } from "@/components/ui/primitives";

type PipelineStatus = {
  analysis_run_id: string;
  dataset: string;
  run_label: string;
  stage: "queued" | "day1" | "day2" | "done" | "failed" | "unknown";
  error: string | null;
  failed_in: string | null;
  day1: { status: string; phase: string; progress: number; verified_anomalies: number; total_anomalies: number; tool_calls: number; llm_calls: number };
  headline: Record<string, number | string | null> | null;
};

const STEPS = [
  { key: "upload", label: "Upload", desc: "File stored and checked" },
  { key: "day1", label: "Parse + Day 1 agents", desc: "Format detection, parsing, log + metric analysis, evidence check" },
  { key: "day2", label: "Day 2 agents", desc: "Correlation ‖ prediction → recommendations → evidence review" },
  { key: "done", label: "Results ready", desc: "Dashboard, report and advisor" },
];

function stepState(step: string, uploadPct: number | null, st: PipelineStatus | null): "done" | "active" | "todo" | "failed" {
  const order = ["upload", "day1", "day2", "done"];
  if (!st) {
    if (step === "upload" && uploadPct !== null) return uploadPct >= 100 ? "done" : "active";
    return "todo";
  }
  if (st.stage === "failed") {
    const failedAt = st.failed_in === "day2" ? "day2" : "day1";
    const i = order.indexOf(step), f = order.indexOf(failedAt);
    return i < f ? "done" : i === f ? "failed" : "todo";
  }
  const cur = st.stage === "queued" ? "day1" : st.stage;
  const i = order.indexOf(step), c = order.indexOf(cur);
  if (st.stage === "done") return "done";
  return i < c ? "done" : i === c ? "active" : "todo";
}

export default function AnalyzePage() {
  const [file, setFile] = useState<File | null>(null);
  const [useLlm, setUseLlm] = useState(true);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [status, setStatus] = useState<PipelineStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!runId) return;
    let stop = false;
    const tick = async () => {
      try {
        const s = await day2Fetch<PipelineStatus>(`/pipeline/${runId}`);
        if (stop) return;
        setStatus(s);
        if (s.stage === "done" || s.stage === "failed") {
          setBusy(false);
          return;
        }
      } catch (e) {
        if (!stop) setError(e instanceof Error ? e.message : "Status check failed");
      }
      if (!stop) setTimeout(tick, 2000);
    };
    void tick();
    return () => {
      stop = true;
    };
  }, [runId]);

  const start = async () => {
    if (!file) {
      setError("Choose a log file first");
      return;
    }
    setError(null);
    setBusy(true);
    setStatus(null);
    setRunId(null);
    try {
      setUploadPct(0);
      const up = await api.uploadFileWithProgress(file, { autoProcess: false }, (p) => setUploadPct(p));
      setUploadPct(100);
      const r = await day2Fetch<{ analysis_run_id: string }>("/pipeline", {
        method: "POST",
        body: JSON.stringify({ uploaded_file_id: up.id, use_llm: useLlm }),
      });
      setRunId(r.analysis_run_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start analysis");
      setBusy(false);
    }
  };

  const q = runId ? `?runId=${runId}` : "";
  return (
    <div className="space-y-6">
      <PageHeader
        title="Analyze a log file"
        description="One click: upload any log → parse (built-in or LLM-learned format) → Day 1 anomaly agents → Day 2 correlation, prediction, recommendations → advisor."
      />
      {error && <ErrorBanner message={error} />}

      <Card>
        <CardContent className="pt-6">
          <div
            role="button"
            tabIndex={0}
            onClick={() => inputRef.current?.click()}
            onKeyDown={(e) => { if (e.key === "Enter") inputRef.current?.click(); }}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => { e.preventDefault(); const f = e.dataTransfer.files?.[0]; if (f) { setFile(f); setError(null); } }}
            className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-[var(--border-strong)] px-6 py-10 text-center hover:bg-[var(--bg-muted)]"
          >
            <UploadCloud className="h-7 w-7 text-[var(--text-secondary)]" />
            <div className="mt-2 text-sm font-medium text-[var(--text-primary)]">{file ? file.name : "Drop a log file here or click to choose"}</div>
            <div className="mt-0.5 text-xs text-[var(--text-secondary)]">
              {file ? `${(file.size / 1024 / 1024).toFixed(2)} MB` : "OpenStack, HDFS, BGL, Apache/Nginx, syslog, Kubernetes, Docker, Java, Python — or an unknown format"}
            </div>
            <input ref={inputRef} type="file" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) { setFile(f); setError(null); } }} />
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
              <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
              Use LLM (Mistral / Nemotron from .env) for unknown formats, event labels and explanations
            </label>
            <Button onClick={() => void start()} disabled={busy}>
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <UploadCloud className="h-3.5 w-3.5" />}
              {busy ? "Analyzing…" : "Analyze"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {(uploadPct !== null || status) && (
        <Card>
          <CardHeader>
            <CardTitle>Pipeline</CardTitle>
            <CardDescription>
              {status ? `${status.dataset} / ${status.run_label} · run ${status.analysis_run_id.slice(0, 8)}` : "Uploading…"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="space-y-3">
              {STEPS.map((s) => {
                const st = stepState(s.key, uploadPct, status);
                return (
                  <li key={s.key} className="flex items-start gap-3">
                    {st === "done" ? <CheckCircle2 className="mt-0.5 h-4 w-4 text-[var(--status-success-fg)]" />
                      : st === "active" ? <Loader2 className="mt-0.5 h-4 w-4 animate-spin text-[var(--accent-primary)]" />
                      : st === "failed" ? <XCircle className="mt-0.5 h-4 w-4 text-[var(--status-error-fg)]" />
                      : <Circle className="mt-0.5 h-4 w-4 text-[var(--text-muted)]" />}
                    <div className="text-xs">
                      <div className="font-medium text-[var(--text-primary)]">{s.label}</div>
                      <div className="text-[var(--text-secondary)]">{s.desc}</div>
                      {s.key === "upload" && uploadPct !== null && uploadPct < 100 && <div className="text-[var(--text-secondary)]">{uploadPct}%</div>}
                      {s.key === "day1" && status && st === "active" && (
                        <div className="text-[var(--text-secondary)]">
                          phase: {status.day1.phase} · {Math.round((status.day1.progress || 0) * (status.day1.progress <= 1 ? 100 : 1))}% · tool calls {status.day1.tool_calls} · LLM calls {status.day1.llm_calls}
                          {" "}· <Link className="underline" href={`/analysis/orchestration?runId=${status.analysis_run_id}`}>watch agents live</Link>
                        </div>
                      )}
                      {s.key === "day1" && status && st === "done" && (
                        <div className="text-[var(--text-secondary)]">{status.day1.status} · {status.day1.verified_anomalies} verified anomalies</div>
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>
            {status?.stage === "failed" && <div className="mt-3"><ErrorBanner message={`Failed in ${status.failed_in}: ${status.error}`} /></div>}
          </CardContent>
        </Card>
      )}

      {status?.stage === "done" && status.headline && (
        <>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
            <MetricCard label="Anomalies (Day 1)" value={String(status.headline.day1_anomalies ?? 0)} tone="blue" />
            <MetricCard label="Incidents" value={String(status.headline.incidents ?? 0)} />
            <MetricCard label="Predictions" value={String(status.headline.predictions ?? 0)} />
            <MetricCard label="Action plans" value={String(status.headline.action_plans ?? 0)} tone="lavender" />
            <MetricCard label="Verified findings" value={String(status.headline.verified_findings ?? 0)} />
          </div>
          <div className="flex flex-wrap gap-2">
            <Link href={`/analysis/day2${q}`}><Button>Open Day 2 intelligence</Button></Link>
            <Link href={`/analysis/day2/advisor${q}`}><Button variant="secondary">Ask the advisor</Button></Link>
            <Link href={`/analysis/anomalies${q}`}><Button variant="outline">Day 1 anomalies</Button></Link>
            <Link href={`/analysis/summary${q}`}><Button variant="outline">Day 1 summary</Button></Link>
            <Badge variant="muted">Results are also kept for later under Day 2 Intelligence</Badge>
          </div>
        </>
      )}
    </div>
  );
}
