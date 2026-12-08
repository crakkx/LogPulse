"use client";

import React, { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  AlertTriangle,
  Clock,
  GitBranch,
  Info,
  Network,
  Server,
} from "lucide-react";
import { api } from "@/lib/api";
import { useTheme } from "@/components/layout/ThemeProvider";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge, severityVariant, statusVariant } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner, LoadingState, StatusIndicator } from "@/components/ui/primitives";
import type { CorrelatedIncidentItem } from "@/types";

function CorrelationsContent() {
  const { theme } = useTheme();
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [incidents, setIncidents] = useState<CorrelatedIncidentItem[]>([]);
  const [selectedIncId, setSelectedIncId] = useState<string>("");
  const [incLoading, setIncLoading] = useState(false);

  const loadIncidents = useCallback(async (runId: string) => {
    setIncLoading(true);
    try {
      const res = await api.listInvestigationIncidents(runId);
      setIncidents(res.items);
      setSelectedIncId((prev) =>
        res.items.some((i) => i.incident_id === prev) ? prev : res.items[0]?.incident_id || ""
      );
    } catch {
      setIncidents([]);
    } finally {
      setIncLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    api
      .listInvestigationIncidents(selectedRun.id)
      .then((res) => {
        if (cancelled) return;
        setIncidents(res.items);
        setSelectedIncId((prev) =>
          res.items.some((i) => i.incident_id === prev) ? prev : res.items[0]?.incident_id || ""
        );
      })
      .catch(() => {
        if (!cancelled) setIncidents([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun]);

  const activeIncident = useMemo(
    () => incidents.find((i) => i.incident_id === selectedIncId) || incidents[0] || null,
    [incidents, selectedIncId]
  );

  // Build clean layered React Flow graph separating node types & observed vs inferred edges
  const { graphNodes, graphEdges } = useMemo(() => {
    if (!activeIncident?.relationship_graph) {
      return { graphNodes: [] as Node[], graphEdges: [] as Edge[] };
    }
    const rawNodes = (activeIncident.relationship_graph.nodes || []).slice(0, 26);
    const rawEdges = activeIncident.relationship_graph.edges || [];

    const byType: Record<string, typeof rawNodes> = {
      anomaly: [],
      log_event: [],
      request: [],
      resource: [],
      service: [],
    };
    for (const n of rawNodes) {
      const bucket = byType[n.node_type] ? n.node_type : "service";
      byType[bucket].push(n);
    }

    const rowOrder = ["anomaly", "log_event", "request", "resource", "service"];
    const nodes: Node[] = [];
    const nodeIds = new Set<string>();
    rowOrder.forEach((rtype, rIdx) => {
      const list = byType[rtype] || [];
      list.forEach((n, cIdx) => {
        nodeIds.add(n.id);
        const isAnom = n.node_type === "anomaly";
        const isReq = n.node_type === "request" || n.node_type === "resource";
        const isSvc = n.node_type === "service";
        nodes.push({
          id: n.id,
          position: { x: 20 + cIdx * 205, y: 20 + rIdx * 115 },
          data: {
            label: (
              <div className="text-left">
                <div className="text-[10px] font-medium uppercase tracking-wide text-[var(--text-muted)]">
                  {n.node_type.replace("_", " ")}
                </div>
                <div className="truncate text-[11px] font-semibold text-[var(--text-primary)] max-w-[165px]">
                  {n.label}
                </div>
              </div>
            ),
          },
          style: {
            borderRadius: 12,
            padding: "8px 10px",
            width: 185,
            background: isAnom
              ? "var(--kpi-blue)"
              : isReq
              ? "var(--kpi-lavender)"
              : isSvc
              ? "var(--bg-surface)"
              : "var(--bg-elevated)",
            border: "1px solid var(--border-strong)",
          },
        });
      });
    });

    const edges: Edge[] = rawEdges
      .filter((e) => nodeIds.has(e.source_node) && nodeIds.has(e.target_node))
      .slice(0, 45)
      .map((e, idx) => {
        const isObserved = e.evidence_status === "observed";
        return {
          id: `e-${idx}-${e.source_node}-${e.target_node}`,
          source: e.source_node,
          target: e.target_node,
          label: `${e.relationship_type}${e.time_delta_seconds !== null ? ` (${e.time_delta_seconds}s)` : ""}`,
          style: {
            stroke: isObserved ? "var(--chart-1)" : "var(--chart-5)",
            strokeDasharray: isObserved ? undefined : "5 4",
            strokeWidth: isObserved ? 1.75 : 1.25,
          },
          labelStyle: { fill: "var(--text-primary)", fontSize: 9 },
          labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.9 },
          markerEnd: { type: MarkerType.ArrowClosed, color: isObserved ? "#1c1c1c" : "#94a3b8" },
        };
      });

    return { graphNodes: nodes, graphEdges: edges };
  }, [activeIncident]);

  return (
    <div className="space-y-6">
      <AnalysisHeaderBar
        title="Incident Correlations"
        subtitle="Hybrid identifier, resource, dependency, and temporal event graphs across services."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          if (selectedRun) void loadIncidents(selectedRun.id);
        }}
      />

      {error && <ErrorBanner message={error} />}

      {(loading || incLoading) && incidents.length === 0 ? (
        <LoadingState rows={3} />
      ) : incidents.length === 0 ? (
        <EmptyState
          icon={Network}
          title="No correlated incidents for this run"
          description="Launch a Day 2 investigation under Analysis Runs (or select a Day 2 run) to view incident groups, timelines, and relationship graphs."
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-12">
          {/* Incident List */}
          <Card className="lg:col-span-4">
            <CardHeader>
              <CardTitle>Incident Groups ({incidents.length})</CardTitle>
              <CardDescription>Click an incident to inspect graph, timeline & evidence</CardDescription>
            </CardHeader>
            <CardContent className="max-h-[760px] space-y-2.5 overflow-y-auto">
              {incidents.map((inc) => (
                <button
                  key={inc.incident_id}
                  type="button"
                  onClick={() => setSelectedIncId(inc.incident_id)}
                  className={`w-full rounded-xl border p-3.5 text-left text-xs transition-colors cursor-pointer ${
                    activeIncident?.incident_id === inc.incident_id
                      ? "border-[var(--accent-primary)] bg-[var(--kpi-blue)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:bg-[var(--bg-muted)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{inc.incident_id}</span>
                    <div className="flex items-center gap-1.5">
                      <Badge variant={severityVariant(inc.severity)}>{inc.severity}</Badge>
                      <StatusIndicator status={inc.validation_status} />
                    </div>
                  </div>
                  <div className="mt-1.5 font-medium text-[var(--text-primary)] leading-snug">
                    {inc.title}
                  </div>
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-1 text-[11px] text-[var(--text-secondary)]">
                    <span>{inc.affected_services.join(", ")}</span>
                    <span className="tabular-nums">
                      conf {(inc.confidence_score * 100).toFixed(0)}% · {inc.related_anomaly_ids.length} anom
                    </span>
                  </div>
                </button>
              ))}
            </CardContent>
          </Card>

          {/* Incident Workspace */}
          {activeIncident && (
            <div className="space-y-6 lg:col-span-8">
              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-sm font-semibold">{activeIncident.incident_id}</span>
                        <Badge variant={severityVariant(activeIncident.severity)}>{activeIncident.severity}</Badge>
                        <Badge variant={statusVariant(activeIncident.validation_status)}>
                          {activeIncident.validation_status}
                        </Badge>
                        <Badge variant="muted">{activeIncident.incident_type}</Badge>
                      </div>
                      <CardTitle className="mt-2 text-base">{activeIncident.title}</CardTitle>
                      <CardDescription className="mt-1 tabular-nums">
                        {activeIncident.start_timestamp || "N/A"} → {activeIncident.end_timestamp || "N/A"}
                      </CardDescription>
                    </div>
                    <div className="rounded-xl bg-[var(--kpi-lavender)] px-4 py-2 text-right">
                      <div className="text-[11px] text-[var(--text-secondary)]">Correlation Confidence</div>
                      <div className="text-lg font-semibold tabular-nums">
                        {(activeIncident.confidence_score * 100).toFixed(0)}%
                      </div>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-4 text-xs">
                  <p className="text-[var(--text-primary)]">{activeIncident.confidence_rationale}</p>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
                      <div className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                        <Server className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
                        Context Enrichment
                      </div>
                      <div className="mt-2 space-y-1.5 text-[11px] text-[var(--text-secondary)]">
                        {Object.values(activeIncident.context_enrichment || {}).map((ctx) => (
                          <div key={ctx.service} className="border-t border-[var(--border-subtle)] pt-1.5 first:border-t-0 first:pt-0">
                            <span className="font-semibold text-[var(--text-primary)]">{ctx.service}</span> ·{" "}
                            env: <span className="font-medium">{ctx.environment}</span> ·{" "}
                            ver: <span className="font-medium">{ctx.version}</span>
                            {ctx.components.length > 0 && (
                              <div className="text-[10px] text-[var(--text-muted)] truncate">
                                components: {ctx.components.join(", ")}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>

                    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
                      <div className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                        <GitBranch className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
                        Linked Day 1 Anomalies ({activeIncident.related_anomaly_ids.length})
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {activeIncident.related_anomaly_ids.map((aid) => (
                          <Link
                            key={aid}
                            href={`/analysis/anomalies/${encodeURIComponent(aid)}?runId=${encodeURIComponent(selectedRun?.id || "")}`}
                          >
                            <Badge variant="accent" className="font-mono hover:underline">
                              {aid}
                            </Badge>
                          </Link>
                        ))}
                      </div>
                      {activeIncident.missing_context.length > 0 && (
                        <div className="mt-2.5 flex items-start gap-1.5 text-[11px] text-[var(--text-muted)]">
                          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                          <span>{activeIncident.missing_context.join(" · ")}</span>
                        </div>
                      )}
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* Event Relationship Graph */}
              <Card>
                <CardHeader>
                  <CardTitle>Event Relationship Graph</CardTitle>
                  <CardDescription>
                    Solid edges represent observed ID/dependency links; dashed edges indicate inferred temporal or pattern proximity
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <div className="h-[420px] w-full overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
                    <ReactFlow
                      nodes={graphNodes}
                      edges={graphEdges}
                      className={theme}
                      fitView
                      fitViewOptions={{ padding: 0.18 }}
                      proOptions={{ hideAttribution: true }}
                      style={{ backgroundColor: "var(--bg-canvas)" }}
                    >
                      <Background color="var(--chart-grid)" gap={20} size={1} />
                      <Controls position="bottom-left" />
                    </ReactFlow>
                  </div>
                </CardContent>
              </Card>

              {/* Chronological Event Timeline */}
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Clock className="h-4 w-4 text-[var(--text-secondary)]" />
                    Chronological Event Timeline ({activeIncident.event_timeline.length})
                  </CardTitle>
                  <CardDescription>
                    Strictly ordered evidence sequence leading up to and during the incident
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-2.5 text-xs">
                  {activeIncident.event_timeline.map((ev) => (
                    <div
                      key={`${ev.sequence_index}-${ev.log_id}`}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold tabular-nums text-[var(--text-muted)]">
                            #{ev.sequence_index}
                          </span>
                          <Badge variant={ev.level === "CRITICAL" || ev.level === "ERROR" ? "error" : "default"}>
                            {ev.service} · {ev.level || "INFO"}
                          </Badge>
                          {ev.request_id && (
                            <span className="font-mono text-[10px] text-[var(--accent-link)]">
                              {ev.request_id}
                            </span>
                          )}
                          {ev.anomaly_id && (
                            <Badge variant="accent" className="font-mono">
                              {ev.anomaly_id}
                            </Badge>
                          )}
                        </div>
                        <span className="tabular-nums text-[var(--text-muted)]">
                          {ev.timestamp || "no-ts"} · <code className="font-mono">{ev.log_id}</code>
                        </span>
                      </div>
                      <div className="mt-1.5 text-[var(--text-primary)]">{ev.summary}</div>
                    </div>
                  ))}
                </CardContent>
              </Card>

              {/* Hypotheses & Alternative Explanations */}
              <Card>
                <CardHeader>
                  <CardTitle>Initiating Signal & Alternative Explanations</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3 text-xs">
                  {activeIncident.possible_initiating_event?.summary ? (
                    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3">
                      <div className="text-[11px] font-semibold text-[var(--text-secondary)]">
                        Possible Initiating Signal ({String(activeIncident.possible_initiating_event.evidence_status || "observed")})
                      </div>
                      <div className="mt-1 text-[var(--text-primary)]">
                        {String(activeIncident.possible_initiating_event.summary)}
                      </div>
                      <div className="mt-1 text-[11px] text-[var(--text-muted)]">
                        {String(activeIncident.possible_initiating_event.note || "")}
                      </div>
                    </div>
                  ) : null}

                  {activeIncident.alternative_explanations.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--text-secondary)]">
                        <AlertTriangle className="h-3.5 w-3.5" />
                        Alternative Explanations & Uncertainty
                      </div>
                      <ul className="list-disc pl-4 space-y-1 text-[11px] text-[var(--text-secondary)]">
                        {activeIncident.alternative_explanations.map((alt, i) => (
                          <li key={i}>{alt}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function CorrelationsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-[var(--text-muted)]">Loading correlations...</div>}>
      <CorrelationsContent />
    </Suspense>
  );
}
