"use client";

import React, { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Download, ExternalLink, FileCheck2, ShieldAlert } from "lucide-react";
import { api } from "@/lib/api";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge, severityVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorBanner, LoadingState } from "@/components/ui/primitives";
import type { Day1SummaryPayload } from "@/types";

function Day1SummaryContent() {
  const { runs, selectedRun, error, reload, selectRun } = useSelectedAnalysisRun();
  const [summary, setSummary] = useState<Day1SummaryPayload | null>(null);
  const [unified, setUnified] = useState<Record<string, unknown> | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);

  const loadSummary = useCallback(async () => {
    if (!selectedRun) return;
    try {
      const inv = await api.getInvestigationSummary(selectedRun.id);
      if (inv && inv.day1_summary) {
        setUnified(inv);
        setSummary(inv.day1_summary as Day1SummaryPayload);
      } else {
        setUnified(null);
        setSummary(inv as unknown as Day1SummaryPayload);
      }
      setSummaryError(null);
    } catch (e) {
      setSummary(null);
      setUnified(null);
      setSummaryError(e instanceof Error ? e.message : "Summary not ready");
    }
  }, [selectedRun]);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    api
      .getInvestigationSummary(selectedRun.id)
      .then((inv) => {
        if (!cancelled) {
          if (inv && inv.day1_summary) {
            setUnified(inv);
            setSummary(inv.day1_summary as Day1SummaryPayload);
          } else {
            setUnified(null);
            setSummary(inv as unknown as Day1SummaryPayload);
          }
          setSummaryError(null);
        }
      })
      .catch((e) => {
        if (!cancelled) {
          setSummary(null);
          setUnified(null);
          setSummaryError(e instanceof Error ? e.message : "Summary not ready");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun]);

  return (
    <div>
      <AnalysisHeaderBar
        title="Investigation Reports"
        subtitle="Audit-ready unified Day 1 & Day 2 intelligence report, evidence provenance, and artifact downloads."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          void loadSummary();
        }}
      />

      {error && <ErrorBanner message={error} />}

      {selectedRun && (
        <div className="mb-6 flex flex-wrap gap-2">
          {Boolean(unified) && (
            <>
              <a href={api.getAnalysisDownloadUrl(selectedRun.id, "final_report_md")} download>
                <Button size="sm">
                  <Download className="h-3.5 w-3.5" />
                  Final Report (.md)
                </Button>
              </a>
              <a href={api.getAnalysisDownloadUrl(selectedRun.id, "final_report_json")} download>
                <Button variant="secondary" size="sm">
                  <Download className="h-3.5 w-3.5" />
                  final_report.json
                </Button>
              </a>
            </>
          )}
          <a href={api.getAnalysisDownloadUrl(selectedRun.id, "summary_md")} download>
            <Button variant={unified ? "outline" : "primary"} size="sm">
              <Download className="h-3.5 w-3.5" />
              Day 1 (.md)
            </Button>
          </a>
          <a href={api.getAnalysisDownloadUrl(selectedRun.id, "summary_json")} download>
            <Button variant="secondary" size="sm">
              <Download className="h-3.5 w-3.5" />
              summary.json
            </Button>
          </a>
          <a href={api.getAnalysisDownloadUrl(selectedRun.id, "anomalies")} download>
            <Button variant="outline" size="sm">
              <Download className="h-3.5 w-3.5" />
              anomalies.json
            </Button>
          </a>
          {Boolean(unified) && (
            <>
              <a href={api.getAnalysisDownloadUrl(selectedRun.id, "correlation_graph")} download>
                <Button variant="outline" size="sm">
                  <Download className="h-3.5 w-3.5" />
                  correlation_graph.json
                </Button>
              </a>
              <a href={api.getAnalysisDownloadUrl(selectedRun.id, "predictions")} download>
                <Button variant="outline" size="sm">
                  <Download className="h-3.5 w-3.5" />
                  predictions.json
                </Button>
              </a>
              <a href={api.getAnalysisDownloadUrl(selectedRun.id, "recommendations")} download>
                <Button variant="outline" size="sm">
                  <Download className="h-3.5 w-3.5" />
                  recommendations.json
                </Button>
              </a>
            </>
          )}
          <a href={api.getAnalysisDownloadUrl(selectedRun.id, "agent_trace")} download>
            <Button variant="outline" size="sm">
              <Download className="h-3.5 w-3.5" />
              agent_trace.json
            </Button>
          </a>
        </div>
      )}

      {summaryError ? (
        <ErrorBanner message={summaryError} />
      ) : summary ? (
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <CardTitle>Executive Summary</CardTitle>
                <Badge variant={unified ? "teal" : "muted"}>
                  {unified ? String(unified.scope || "Unified Day 1 + Day 2") : summary.scope}
                </Badge>
              </div>
              <CardDescription>
                {summary.dataset_overview.dataset} / {summary.dataset_overview.run_id} ·{" "}
                {summary.dataset_overview.total_records.toLocaleString()} records
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <p className="text-sm leading-relaxed text-[var(--text-primary)]">
                {String(unified?.executive_summary || summary.executive_summary)}
              </p>
              {Boolean(unified) && (
                <div className="grid gap-3 sm:grid-cols-3 text-xs">
                  <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--kpi-blue)] p-3.5">
                    <div className="text-[11px] font-medium text-[var(--text-muted)]">
                      Correlated Incidents
                    </div>
                    <div className="mt-1 text-lg font-semibold tabular-nums text-[var(--text-primary)]">
                      {selectedRun?.correlated_incidents ?? 0}
                    </div>
                  </div>
                  <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--kpi-lavender)] p-3.5">
                    <div className="text-[11px] font-medium text-[var(--text-muted)]">
                      Elevated Risk / Forecasts
                    </div>
                    <div className="mt-1 text-lg font-semibold tabular-nums text-[var(--text-primary)]">
                      {selectedRun?.predicted_risks ?? 0}
                    </div>
                  </div>
                  <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
                    <div className="text-[11px] font-medium text-[var(--text-muted)]">
                      Validated Recommendations
                    </div>
                    <div className="mt-1 text-lg font-semibold tabular-nums text-[var(--text-primary)]">
                      {selectedRun?.recommendations_count ?? 0}
                    </div>
                  </div>
                </div>
              )}
              <div className="grid gap-3 sm:grid-cols-2 text-xs">
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
                  <div className="text-[11px] font-medium text-[var(--text-muted)]">
                    Baseline Reference Period
                  </div>
                  <div className="mt-1 tabular-nums text-[var(--text-primary)]">
                    {summary.baseline_period.start || "N/A"} →{" "}
                    {summary.baseline_period.end || "N/A"}
                  </div>
                  <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
                    Mode: {summary.baseline_period.reference_type}
                  </div>
                </div>
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
                  <div className="text-[11px] font-medium text-[var(--text-muted)]">
                    Evaluation Period
                  </div>
                  <div className="mt-1 tabular-nums text-[var(--text-primary)]">
                    {summary.evaluation_period.start || "N/A"} →{" "}
                    {summary.evaluation_period.end || "N/A"}
                  </div>
                  <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
                    Duration: {summary.evaluation_period.duration_seconds ?? "N/A"}s
                  </div>
                </div>
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Methods Applied & Skipped</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div>
                  <div className="mb-1.5 font-medium text-[var(--text-secondary)]">Executed</div>
                  <div className="flex flex-wrap gap-1.5">
                    {summary.analysis_methods_used.map((m) => (
                      <Badge key={m} variant="default">
                        {m}
                      </Badge>
                    ))}
                  </div>
                </div>
                {summary.analysis_methods_skipped.length > 0 && (
                  <div className="border-t border-[var(--border-subtle)] pt-3 space-y-1.5">
                    <div className="font-medium text-[var(--status-warning-fg)]">
                      Skipped Methods (Dynamic Routing)
                    </div>
                    {summary.analysis_methods_skipped.map((sk, idx) => (
                      <div
                        key={idx}
                        className="rounded-lg border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] px-3 py-2 text-[11px] text-[var(--status-warning-fg)]"
                      >
                        <strong>{sk.method}:</strong> {sk.reason}
                      </div>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <ShieldAlert className="h-4 w-4 text-[var(--text-secondary)]" />
                  Limitations & Unresolved Findings
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {summary.data_quality_limitations.length === 0 &&
                summary.unresolved_findings.length === 0 ? (
                  <div className="text-[var(--text-muted)]">
                    No material data quality limitations recorded.
                  </div>
                ) : (
                  <>
                    {summary.data_quality_limitations.map((l, i) => (
                      <div
                        key={i}
                        className="rounded-lg border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] px-3 py-2 text-[11px] text-[var(--status-warning-fg)]"
                      >
                        {l}
                      </div>
                    ))}
                    {summary.unresolved_findings.length > 0 && (
                      <div className="text-[11px] text-[var(--status-error-fg)]">
                        {summary.unresolved_findings.length} unverified candidate(s) preserved
                        explicitly after retry bounds.
                      </div>
                    )}
                  </>
                )}
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>
                  Early Warning Signals ({summary.observed_early_warning_signals.length})
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2.5 text-xs">
                {summary.observed_early_warning_signals.slice(0, 10).map((ew) => (
                  <div
                    key={ew.anomaly_id}
                    className="flex items-start justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3"
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold">{ew.anomaly_id}</span>
                        <Badge variant={severityVariant(ew.severity)}>{ew.severity}</Badge>
                        <span className="text-[var(--text-secondary)]">{ew.service}</span>
                      </div>
                      <div className="mt-1 font-medium">{ew.title}</div>
                      <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                        logs: {ew.supporting_log_ids.join(", ") || "none"}
                      </div>
                    </div>
                    <Link
                      href={`/analysis/anomalies/${encodeURIComponent(ew.anomaly_id)}?runId=${encodeURIComponent(summary.analysis_run_id)}`}
                      className="shrink-0 text-[var(--accent-link)] hover:underline"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                    </Link>
                  </div>
                ))}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <FileCheck2 className="h-4 w-4 text-[var(--text-secondary)]" />
                  Structured Day 2 Handoff Payload
                </CardTitle>
                <CardDescription>
                  Artifact pointers and verified time windows prepared for Day 2 root-cause correlation
                </CardDescription>
              </CardHeader>
              <CardContent>
                <pre className="max-h-96 overflow-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 font-mono text-[11px]">
                  {JSON.stringify(summary.day2_handoff, null, 2)}
                </pre>
              </CardContent>
            </Card>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default function Day1SummaryPage() {
  return (
    <Suspense fallback={<LoadingState rows={3} />}>
      <Day1SummaryContent />
    </Suspense>
  );
}
