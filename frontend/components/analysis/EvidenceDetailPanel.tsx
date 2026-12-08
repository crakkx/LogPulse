"use client";

import React from "react";
import { CheckCircle2, FileCode2, ShieldAlert, XCircle } from "lucide-react";
import { Badge, severityVariant, statusVariant } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { AnomalyDetailResponse } from "@/types";

export function EvidenceDetailPanel({ detail }: { detail: AnomalyDetailResponse }) {
  const { anomaly, validation_history, evidence } = detail;

  return (
    <div className="space-y-6">
      {/* Header Summary Card */}
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-sm font-semibold">{anomaly.anomaly_id}</span>
                <Badge variant={severityVariant(anomaly.severity)}>{anomaly.severity}</Badge>
                <Badge variant={statusVariant(anomaly.validation_status)}>
                  {anomaly.validation_status}
                </Badge>
                <Badge variant="muted">{anomaly.anomaly_type}</Badge>
              </div>
              <CardTitle className="mt-2 text-base">{anomaly.title}</CardTitle>
              <CardDescription className="mt-1">
                Service: <strong>{anomaly.affected_service}</strong> · Component:{" "}
                <strong>{anomaly.affected_component || "N/A"}</strong> · Window:{" "}
                <span className="tabular-nums">
                  {anomaly.window_start || "point-event"} → {anomaly.window_end || "point-event"}
                </span>
              </CardDescription>
            </div>

            <div className="rounded-xl bg-[var(--kpi-blue)] px-4 py-2.5 text-right">
              <div className="text-[11px] font-medium text-[var(--text-secondary)]">
                Anomaly Intensity
              </div>
              <div className="text-xl font-semibold tabular-nums text-[var(--text-primary)]">
                {anomaly.anomaly_score.toFixed(1)}{" "}
                <span className="text-xs font-normal text-[var(--text-muted)]">/ 100</span>
              </div>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-xs leading-relaxed text-[var(--text-primary)]">
            {anomaly.evidence_summary}
          </p>

          <div className="flex flex-wrap gap-1.5">
            {anomaly.detected_by.map((d) => (
              <Badge key={d} variant="default">
                detector: {d}
              </Badge>
            ))}
          </div>

          {anomaly.limitations.length > 0 && (
            <div className="rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] p-3 text-xs text-[var(--status-warning-fg)]">
              <div className="flex items-center gap-1.5 font-semibold">
                <ShieldAlert className="h-4 w-4" />
                Recorded Limitations
              </div>
              <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-[11px]">
                {anomaly.limitations.map((l, idx) => (
                  <li key={idx}>{l}</li>
                ))}
              </ul>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Metric Comparisons + DuckDB Verification History */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Observed Metrics vs Baseline</CardTitle>
            <CardDescription>Recalculated measurements from Parquet windows</CardDescription>
          </CardHeader>
          <CardContent>
            {anomaly.metrics.length === 0 ? (
              <div className="text-xs text-[var(--text-muted)]">
                Semantic or template anomaly without numerical deviation series.
              </div>
            ) : (
              <div className="space-y-2.5 text-xs">
                {anomaly.metrics.map((m, idx) => (
                  <div
                    key={`${m.name}-${idx}`}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold">{m.name}</span>
                      <Badge variant="muted">n={m.observation_count}</Badge>
                    </div>
                    <div className="mt-1.5 flex flex-wrap gap-4 text-[11px] text-[var(--text-secondary)]">
                      <span>
                        Observed:{" "}
                        <strong className="tabular-nums text-[var(--text-primary)]">
                          {m.observed ?? "Unavailable"}
                        </strong>{" "}
                        {m.unit || ""}
                      </span>
                      <span>
                        Baseline:{" "}
                        <strong className="tabular-nums text-[var(--text-primary)]">
                          {m.baseline ?? "Cold-start"}
                        </strong>{" "}
                        {m.unit || ""}
                      </span>
                      {m.deviation_percent !== null && (
                        <span>
                          Delta:{" "}
                          <strong className="tabular-nums text-[var(--status-warning-fg)]">
                            +{m.deviation_percent}%
                          </strong>
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Verification Checks ({validation_history.length})</CardTitle>
            <CardDescription>
              Deterministic DuckDB checks over extracted CSV & Parquet files
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {validation_history.map((v, i) => (
              <div
                key={i}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3"
              >
                <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-2">
                  <span className="font-semibold tabular-nums">Pass #{v.attempt_number}</span>
                  <Badge variant={statusVariant(v.validation_status)}>{v.validation_status}</Badge>
                </div>
                {v.verified_claims.length > 0 && (
                  <ul className="mt-2 space-y-1 text-[11px] text-[var(--status-success-fg)]">
                    {v.verified_claims.map((c, j) => (
                      <li key={j} className="flex items-start gap-1.5">
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span>{c}</span>
                      </li>
                    ))}
                  </ul>
                )}
                {v.unsupported_claims.length > 0 && (
                  <ul className="mt-2 space-y-1 text-[11px] text-[var(--status-error-fg)]">
                    {v.unsupported_claims.map((c, j) => (
                      <li key={j} className="flex items-start gap-1.5">
                        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span>{c}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      {/* Verbatim Raw Log Provenance */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <FileCode2 className="h-4 w-4 text-[var(--text-secondary)]" />
            Verified Supporting Raw Logs ({evidence.length})
          </CardTitle>
          <CardDescription>
            Exact unmodified log records mapped directly to extracted CSV line numbers
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-2.5">
          {evidence.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[var(--border-subtle)] py-8 text-center text-xs text-[var(--text-muted)]">
              No raw log rows verified for this anomaly.
            </div>
          ) : (
            evidence.map((ev) => (
              <div
                key={ev.log_id}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-secondary)]">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold text-[var(--text-primary)]">
                      {ev.log_id}
                    </span>
                    <span className="font-mono">
                      {ev.source_file}:{ev.line_number}
                    </span>
                    {ev.service && <Badge variant="muted">{ev.service}</Badge>}
                    {ev.level && <Badge variant={severityVariant(ev.level)}>{ev.level}</Badge>}
                  </div>
                  <span className="font-mono">{ev.timestamp || "no-timestamp"}</span>
                </div>
                <pre className="mt-2 overflow-x-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-2.5 font-mono text-[11px] whitespace-pre-wrap break-all">
                  {ev.raw_log}
                </pre>
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}
