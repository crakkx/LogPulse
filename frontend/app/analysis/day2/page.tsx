"use client";

import React, { Suspense } from "react";
import Link from "next/link";
import { Activity, AlertTriangle, GitMerge, Lightbulb, ShieldCheck, TrendingUp } from "lucide-react";
import { Day2Shell } from "@/components/day2/Day2Shell";
import { Badge, severityVariant } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { MetricCard } from "@/components/ui/primitives";
import { confVariant, fmtTime, PRED_TYPE_LABEL, riskVariant, type Day2Summary } from "@/lib/day2";

const AGENT_LABEL: Record<string, string> = {
  supervisor: "Supervisor",
  correlation: "Correlation",
  prediction: "Prediction",
  recommendation: "Recommendation",
  evidence_insight_review: "Evidence review",
};

function Overview({ summary, runId }: { summary: Day2Summary; runId: string }) {
  const h = summary.headline;
  const q = `?runId=${runId}`;
  const incidents = summary.correlation.incidents || [];
  const risks = summary.prediction.service_risk || [];
  const plans = summary.recommendation.plans || [];
  const acts = Object.fromEntries((summary.recommendation.recommendations || []).map((a) => [a.recommendation_id, a]));

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-6">
        <MetricCard label="Day 1 anomalies" value={h.day1_anomalies} subtext={`${h.day1_verified_anomalies} verified`} icon={Activity} />
        <MetricCard label="Incidents" value={h.incidents} subtext={`${h.multi_service_incidents} multi-service`} tone="blue" icon={GitMerge} />
        <MetricCard label="Predictions" value={h.predictions} subtext={`${h.forecast_breaches} forecast breach · ${h.ongoing_incidents} ongoing`} icon={TrendingUp} />
        <MetricCard label="Risky services" value={h.high_risk_services + h.medium_risk_services} subtext={`${h.high_risk_services} high · ${h.medium_risk_services} medium`} tone="lavender" icon={AlertTriangle} />
        <MetricCard label="Action plans" value={h.action_plans} subtext={`${h.actions} actions`} icon={Lightbulb} />
        <MetricCard label="Evidence review" value={`${h.verified_findings}/${h.verified_findings + h.unverified_findings}`} subtext="findings verified" icon={ShieldCheck} />
      </div>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-2">
            <CardTitle>Executive summary</CardTitle>
            <Badge variant={summary.executive_summary_mode === "llm" ? "teal" : "muted"}>
              {summary.executive_summary_mode === "llm" ? "LLM-written from verified facts" : "deterministic"}
            </Badge>
          </div>
          <CardDescription>
            {summary.dataset}/{summary.day1_run_label} · prediction cutoff {fmtTime(h.prediction_cutoff)} · generated {fmtTime(summary.generated_at)}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <p className="text-sm leading-relaxed text-[var(--text-primary)]">{summary.executive_summary}</p>
          {summary.replay && (
            <p className="mt-3 rounded-lg bg-[var(--bg-muted)] px-3 py-2 text-xs text-[var(--text-secondary)]">
              Replay: {summary.replay.hits}/{summary.replay.future_predictions} forward-looking predictions were followed by a real anomaly within their horizon
              (scored after predictions were saved).
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Multi-agent execution (actual trace)</CardTitle>
          <CardDescription>
            Supervisor plan: {(summary.plan?.reasons || []).join(" · ")}
            {Object.keys(summary.retries || {}).length > 0 && ` · reinvestigations: ${JSON.stringify(summary.retries)}`}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ol className="space-y-1.5">
            {summary.agent_trace.map((t, i) => (
              <li key={i} className="flex flex-wrap items-start gap-2 text-[11px]">
                <span className="w-5 shrink-0 text-right font-mono text-[var(--text-muted)]">{i + 1}</span>
                <Badge variant={t.agent === "supervisor" ? "muted" : "teal"}>{AGENT_LABEL[t.agent] || t.agent}</Badge>
                <span className="font-mono text-[var(--text-secondary)]">{t.task}</span>
                {t.parallel_group && <Badge variant="accent">parallel: {t.parallel_group}</Badge>}
                <span className="text-[var(--text-primary)]">{t.summary}</span>
                <span className="text-[var(--text-muted)]">{Math.round(t.duration_ms)} ms</span>
                {t.tools?.length > 0 && <span className="text-[var(--text-muted)]">tools: {t.tools.join(", ")}</span>}
              </li>
            ))}
          </ol>
        </CardContent>
      </Card>

      <div className="grid gap-6 xl:grid-cols-3">
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle>Top incidents</CardTitle>
              <Link className="text-xs text-[var(--text-secondary)] hover:underline" href={`/analysis/day2/incidents${q}`}>All →</Link>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            {incidents.length === 0 && <p className="text-xs text-[var(--text-secondary)]">No incidents.</p>}
            {incidents.slice(0, 5).map((i) => (
              <Link key={i.incident_id} href={`/analysis/day2/incidents${q}&incident=${i.incident_id}`} className="block rounded-lg border border-[var(--border-subtle)] p-2.5 hover:bg-[var(--bg-muted)]">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-mono text-[11px] text-[var(--text-secondary)]">{i.incident_id}</span>
                  <Badge variant={severityVariant(i.severity)}>{i.severity}</Badge>
                  <Badge variant={confVariant(i.correlation_confidence)}>{i.correlation_confidence}</Badge>
                </div>
                <div className="mt-1 text-xs text-[var(--text-primary)]">{i.title}</div>
                <div className="text-[11px] text-[var(--text-secondary)]">{fmtTime(i.start)} · {i.anomaly_ids.length} anomalies</div>
              </Link>
            ))}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle>Service risk</CardTitle>
              <Link className="text-xs text-[var(--text-secondary)] hover:underline" href={`/analysis/day2/predictions${q}`}>Details →</Link>
            </div>
            <CardDescription>Heuristic score 0–100, not a probability.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {risks.slice(0, 6).map((r) => (
              <div key={r.service} className="rounded-lg border border-[var(--border-subtle)] p-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs">{r.service}</span>
                  <Badge variant={riskVariant(r.risk_level)}>{r.risk_level} · {r.risk_score}</Badge>
                </div>
                <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
                  {r.prediction_type ? PRED_TYPE_LABEL[r.prediction_type] || r.prediction_type : "No prediction"} · {r.why}
                </div>
              </div>
            ))}
            {(summary.prediction.abstentions || []).slice(0, 3).map((a, i) => (
              <p key={i} className="text-[11px] text-[var(--text-muted)]">Abstained ({a.scope}): {a.reason}</p>
            ))}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle>First actions</CardTitle>
              <Link className="text-xs text-[var(--text-secondary)] hover:underline" href={`/analysis/day2/recommendations${q}`}>All →</Link>
            </div>
            <CardDescription>Diagnostics first; nothing is executed automatically.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {plans.length === 0 && <p className="text-xs text-[var(--text-secondary)]">Nothing to recommend.</p>}
            {plans.slice(0, 4).map((p) => (
              <div key={p.plan_id} className="rounded-lg border border-[var(--border-subtle)] p-2.5">
                <div className="flex items-center gap-1.5">
                  <Badge variant={p.priority === "high" ? "critical" : p.priority === "medium" ? "warning" : "accent"}>{p.priority}</Badge>
                  <span className="text-xs text-[var(--text-primary)]">{p.summary}</span>
                </div>
                {p.action_ids[0] && <div className="mt-1 text-[11px] text-[var(--text-secondary)]">1. {acts[p.action_ids[0]]?.action}</div>}
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Limitations</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="list-disc space-y-1 pl-4 text-[11px] text-[var(--text-secondary)]">
            {summary.limitations.map((l, i) => (
              <li key={i}>{l}</li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}

export default function Day2OverviewPage() {
  return (
    <Suspense fallback={null}>
      <Day2Shell title="Day 2 — Incident Intelligence" subtitle="Correlated incidents, predicted risks, recommended actions and the advisor, built on a finished Day 1 run.">
        {({ summary, runId }) => <Overview summary={summary} runId={runId} />}
      </Day2Shell>
    </Suspense>
  );
}
