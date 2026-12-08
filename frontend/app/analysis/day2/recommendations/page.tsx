"use client";

import React, { Suspense } from "react";
import Link from "next/link";
import { ShieldAlert } from "lucide-react";
import { Day2Shell } from "@/components/day2/Day2Shell";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { statusBadge, type Day2Summary } from "@/lib/day2";

function RecView({ summary, runId }: { summary: Day2Summary; runId: string }) {
  const rec = summary.recommendation;
  const acts = Object.fromEntries((rec.recommendations || []).map((a) => [a.recommendation_id, a]));
  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-muted)] px-4 py-2.5 text-[11px] text-[var(--text-secondary)]">
        Actions come from a generic troubleshooting knowledge base ({rec.knowledge_base?.entries ?? "?"} playbooks), matched to the evidence. They are
        not company runbooks, nothing is executed automatically, disruptive steps need human approval, and recovery time is unknown.
      </div>
      {rec.plans.length === 0 && <p className="text-xs text-[var(--text-secondary)]">No incident or elevated risk needed action.</p>}
      {rec.plans.map((p) => (
        <Card key={p.plan_id}>
          <CardHeader>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-[11px] text-[var(--text-secondary)]">#{p.rank} {p.plan_id}</span>
              <Badge variant={p.priority === "high" ? "critical" : p.priority === "medium" ? "warning" : "accent"}>{p.priority} priority</Badge>
              <Badge variant="muted">{p.kind === "preventive" ? "preventive (predicted risk)" : "incident response"}</Badge>
              {p.failure_categories.map((c) => <Badge key={c} variant="teal">{c.replace(/_/g, " ")}</Badge>)}
            </div>
            <CardTitle className="mt-1">{p.summary}</CardTitle>
            <CardDescription>
              {p.incident_id && (
                <Link className="hover:underline" href={`/analysis/day2/incidents?runId=${runId}&incident=${p.incident_id}`}>{p.incident_id}</Link>
              )}
              {p.prediction_ids.length > 0 && ` · predictions ${p.prediction_ids.join(", ")}`} · services {p.target_services.join(", ")}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {p.explanation_llm && <p className="text-xs text-[var(--text-primary)]">{p.explanation_llm}</p>}
            <ol className="space-y-2">
              {p.action_ids.map((id, i) => {
                const a = acts[id];
                if (!a) return null;
                return (
                  <li key={id} className="rounded-lg border border-[var(--border-subtle)] p-2.5 text-[11px]">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-[var(--text-muted)]">{i + 1}.</span>
                      <Badge variant={a.action_type === "diagnostic" ? "accent" : "warning"}>{a.action_type}</Badge>
                      {a.requires_human_approval && (
                        <Badge variant="critical"><ShieldAlert className="mr-0.5 inline h-3 w-3" />needs approval</Badge>
                      )}
                      <Badge variant={statusBadge(a.validation_status)}>{a.validation_status || "pending"}</Badge>
                      <span className="text-xs font-medium text-[var(--text-primary)]">{a.action}</span>
                    </div>
                    <div className="mt-1 text-[var(--text-secondary)]">Why: {a.justification}</div>
                    <div className="mt-0.5 text-[var(--text-secondary)]">Expected impact: {a.expected_impact} · Recovery time: {a.expected_recovery_time}</div>
                    {a.preconditions.length > 0 && <div className="mt-0.5 text-[var(--text-secondary)]">Preconditions: {a.preconditions.join("; ")}</div>}
                    {a.possible_risks.length > 0 && <div className="mt-0.5 text-[var(--text-secondary)]">Risks: {a.possible_risks.join("; ")}</div>}
                    <div className="mt-0.5 text-[var(--text-secondary)]">Verify: {a.verification_steps.join("; ")}</div>
                    <div className="mt-0.5 text-[var(--text-muted)]">
                      Source: {a.knowledge_source} · evidence: {[...a.supporting_anomaly_ids.slice(0, 4), ...a.supporting_log_ids.slice(0, 2)].join(", ") || "—"}
                    </div>
                  </li>
                );
              })}
            </ol>
            {p.history?.observed_recovery && (
              <p className="text-[11px] text-[var(--text-secondary)]">
                History: seen {p.history.seen_before}× before ({p.history.previous_incident_ids.join(", ")}). {p.history.observed_recovery}
              </p>
            )}
            {p.missing_information.length > 0 && (
              <p className="text-[11px] text-[var(--text-muted)]">Missing information: {p.missing_information.join(" ")}</p>
            )}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

export default function RecommendationsPage() {
  return (
    <Suspense fallback={null}>
      <Day2Shell title="Recommended actions" subtitle="Evidence-grounded, diagnostics first, with preconditions, risks, verification and approval requirements.">
        {({ summary, runId }) => <RecView summary={summary} runId={runId} />}
      </Day2Shell>
    </Suspense>
  );
}
