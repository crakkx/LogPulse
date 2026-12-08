"use client";

import React, { Suspense, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Background, Controls, MarkerType, Position, ReactFlow, type Edge, type Node } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Day2Shell } from "@/components/day2/Day2Shell";
import { Badge, severityVariant } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { confVariant, fmtTime, statusBadge, type Incident } from "@/lib/day2";
import { cn } from "@/lib/utils";

const NODE_STYLE: Record<string, React.CSSProperties> = {
  anomaly: { background: "var(--status-error-bg)", border: "1px solid var(--status-error-border)", color: "var(--status-error-fg)" },
  service: { background: "var(--kpi-blue)", border: "1px solid var(--border-subtle)", color: "var(--text-primary)" },
  component: { background: "var(--bg-muted)", border: "1px solid var(--border-subtle)", color: "var(--text-secondary)" },
  identifier: { background: "var(--kpi-lavender)", border: "1px solid var(--border-subtle)", color: "var(--text-primary)" },
};
const COLUMN: Record<string, number> = { identifier: 0, anomaly: 1, service: 2, component: 3 };

function IncidentGraph({ inc }: { inc: Incident }) {
  const { nodes, edges } = useMemo(() => {
    const counts: Record<string, number> = {};
    const ns: Node[] = inc.graph.nodes.map((n) => {
      const col = COLUMN[n.type] ?? 1;
      const row = (counts[n.type] = (counts[n.type] ?? -1) + 1);
      return {
        id: n.id,
        position: { x: col * 250, y: row * 80 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        data: { label: `${n.type === "anomaly" ? n.id + " · " : ""}${n.label}` },
        style: { ...NODE_STYLE[n.type], borderRadius: 10, fontSize: 11, width: 200, padding: 6 },
      };
    });
    const seen = new Set<string>();
    const es: Edge[] = [];
    inc.graph.edges.forEach((e, i) => {
      const key = `${e.source}-${e.target}-${e.type}`;
      if (seen.has(key)) return;
      seen.add(key);
      const inferred = e.status === "inferred";
      es.push({
        id: `e${i}`,
        source: e.source,
        target: e.target,
        label: ["occurs_in", "has_component", "references"].includes(e.type) ? undefined : e.type,
        animated: false,
        style: { strokeDasharray: inferred ? "5 4" : undefined, stroke: inferred ? "var(--chart-axis)" : "var(--accent-primary)" },
        labelStyle: { fontSize: 10, fill: "var(--text-secondary)" },
        markerEnd: { type: MarkerType.ArrowClosed },
      });
    });
    return { nodes: ns, edges: es };
  }, [inc]);
  return (
    <div className="h-[340px] w-full overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
      <ReactFlow nodes={nodes} edges={edges} fitView fitViewOptions={{ padding: 0.15 }} proOptions={{ hideAttribution: true }} nodesConnectable={false}>
        <Background color="var(--chart-grid)" gap={20} size={1} />
        <Controls position="bottom-left" showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

function IncidentDetail({ inc }: { inc: Incident }) {
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs text-[var(--text-secondary)]">{inc.incident_id}</span>
            <Badge variant={severityVariant(inc.severity)}>{inc.severity}</Badge>
            <Badge variant={confVariant(inc.correlation_confidence)}>confidence {inc.correlation_confidence}</Badge>
            <Badge variant={statusBadge(inc.validation_status)}>{inc.validation_status || "pending"}</Badge>
          </div>
          <CardTitle className="mt-1">{inc.title}</CardTitle>
          <CardDescription>
            {fmtTime(inc.start)} → {fmtTime(inc.end)} · services: {inc.services.join(", ")} · {inc.confidence_rationale}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-xs">
          <div className="rounded-lg bg-[var(--bg-muted)] p-3">
            <div className="font-medium text-[var(--text-primary)]">Possible initiating event</div>
            <div className="mt-1 text-[var(--text-primary)]">
              {inc.root_cause_candidate.title} in <span className="font-mono">{inc.root_cause_candidate.service}</span> ({inc.root_cause_candidate.anomaly_id})
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--text-secondary)]">{inc.root_cause_candidate.reason}</div>
            {(inc.root_cause_candidate.event_templates || []).filter(Boolean).slice(0, 1).map((t, i) => (
              <div key={i} className="mt-1 font-mono text-[10.5px] text-[var(--text-secondary)]">template: {t}</div>
            ))}
          </div>
          {inc.propagation_sequence.length > 1 && (
            <div className="text-[11px] text-[var(--text-secondary)]">
              Possible propagation: {inc.propagation_sequence.map((p) => `${p.service} (${fmtTime(p.first_seen).slice(11)})`).join(" → ")}
            </div>
          )}
          <div className="flex flex-wrap gap-1.5">
            {inc.observed_relationships.map((r) => <Badge key={`o${r}`} variant="success">observed: {r}</Badge>)}
            {inc.inferred_relationships.map((r) => <Badge key={`i${r}`} variant="muted">inferred: {r}</Badge>)}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Relationship graph</CardTitle>
          <CardDescription>Solid = observed in the logs (same request/resource/template). Dashed = inferred (timing, semantic similarity, possible propagation).</CardDescription>
        </CardHeader>
        <CardContent>
          <IncidentGraph inc={inc} />
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Event timeline</CardTitle>
          </CardHeader>
          <CardContent>
            <ol className="space-y-2">
              {inc.timeline.map((t) => (
                <li key={t.anomaly_id} className="text-[11px]">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-mono text-[var(--text-secondary)]">{fmtTime(t.time)}</span>
                    <Badge variant={severityVariant(t.severity)}>{t.severity}</Badge>
                    <span className="font-mono">{t.service}</span>
                    <span>{t.title}</span>
                    <span className="text-[var(--text-muted)]">({t.anomaly_id})</span>
                  </div>
                  {t.evidence_log && (
                    <pre className="mt-1 overflow-x-auto whitespace-pre-wrap break-all rounded-md bg-[var(--bg-muted)] px-2 py-1 font-mono text-[10.5px] text-[var(--text-secondary)]">
                      [{t.evidence_log.log_id}] {t.evidence_log.raw_log}
                    </pre>
                  )}
                </li>
              ))}
            </ol>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Relationship evidence</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-[11px]">
            {inc.links.length === 0 && <p className="text-[var(--text-secondary)]">Single anomaly — no relationships.</p>}
            {inc.links.slice(0, 12).map((l, i) => (
              <div key={i} className="rounded-lg border border-[var(--border-subtle)] p-2">
                <div className="flex items-center gap-1.5">
                  <span className="font-mono">{l.from} → {l.to}</span>
                  <Badge variant={l.strength === "strong" ? "success" : l.strength === "medium" ? "warning" : "muted"}>{l.strength}</Badge>
                  <span className="text-[var(--text-muted)]">{Math.round(l.gap_seconds)}s apart</span>
                </div>
                {l.relationships.map((r, j) => (
                  <div key={j} className="mt-1 text-[var(--text-secondary)]">
                    <span className={cn("font-medium", r.status === "observed" ? "text-[var(--status-success-fg)]" : "text-[var(--text-primary)]")}>{r.type}</span> ({r.status}): {r.explanation}
                  </div>
                ))}
              </div>
            ))}
            {inc.identifier_traces.map((tr) => (
              <div key={tr.identifier} className="rounded-lg bg-[var(--bg-muted)] p-2">
                <div className="font-medium text-[var(--text-primary)]">Trace of {tr.identifier}</div>
                {tr.logs.slice(0, 6).map((lg) => (
                  <div key={lg.log_id} className="mt-0.5 font-mono text-[10.5px] text-[var(--text-secondary)]">
                    {fmtTime(lg.timestamp)} {lg.service} {lg.level}: {lg.raw_log.slice(0, 160)}
                  </div>
                ))}
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Alternative explanations & missing context</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="list-disc space-y-1 pl-4 text-[11px] text-[var(--text-secondary)]">
            {inc.alternative_explanations.map((a, i) => <li key={`a${i}`}>{a}</li>)}
            {inc.missing_context.map((a, i) => <li key={`m${i}`}>{a}</li>)}
            {inc.recurrence && inc.recurrence.seen_before > 0 && (
              <li>
                Similar pattern seen {inc.recurrence.seen_before} time(s) before ({inc.recurrence.previous_incident_ids.join(", ")}); first at {fmtTime(inc.recurrence.first_seen)}.
              </li>
            )}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}

function IncidentsView({ incidents }: { incidents: Incident[] }) {
  const params = useSearchParams();
  const [selected, setSelected] = useState<string>(params.get("incident") || incidents[0]?.incident_id || "");
  const inc = incidents.find((i) => i.incident_id === selected) || incidents[0];
  if (!incidents.length) return <p className="text-xs text-[var(--text-secondary)]">No incidents were formed for this run.</p>;
  return (
    <div className="grid gap-5 xl:grid-cols-12">
      <Card className="xl:col-span-4">
        <CardHeader>
          <CardTitle>Incidents ({incidents.length})</CardTitle>
          <CardDescription>Ranked by severity, then score.</CardDescription>
        </CardHeader>
        <CardContent className="max-h-[900px] space-y-2 overflow-y-auto">
          {incidents.map((i) => (
            <button
              key={i.incident_id}
              onClick={() => setSelected(i.incident_id)}
              className={cn(
                "block w-full rounded-lg border p-2.5 text-left transition-colors",
                inc?.incident_id === i.incident_id ? "border-[var(--accent-primary)] bg-[var(--bg-muted)]" : "border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
              )}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-[11px] text-[var(--text-secondary)]">{i.incident_id}</span>
                <Badge variant={severityVariant(i.severity)}>{i.severity}</Badge>
                <Badge variant={confVariant(i.correlation_confidence)}>{i.correlation_confidence}</Badge>
                {i.recurrence && i.recurrence.seen_before > 0 && <Badge variant="muted">recurring ×{i.recurrence.seen_before}</Badge>}
              </div>
              <div className="mt-1 text-xs text-[var(--text-primary)]">{i.title}</div>
              <div className="text-[11px] text-[var(--text-secondary)]">
                {fmtTime(i.start)} · {i.anomaly_ids.length} anomalies · {i.services.join(", ")}
              </div>
            </button>
          ))}
        </CardContent>
      </Card>
      <div className="xl:col-span-8">{inc && <IncidentDetail inc={inc} />}</div>
    </div>
  );
}

export default function IncidentsPage() {
  return (
    <Suspense fallback={null}>
      <Day2Shell title="Correlated incidents" subtitle="Anomalies grouped by shared identifiers, event types, semantic similarity and timing, with evidence for every link.">
        {({ summary }) => <IncidentsView incidents={summary.correlation.incidents || []} />}
      </Day2Shell>
    </Suspense>
  );
}
