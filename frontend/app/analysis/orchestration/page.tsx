"use client";

import React, { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Cpu,
  RotateCcw,
  ShieldCheck,
  Wrench,
} from "lucide-react";
import { api } from "@/lib/api";
import { useTheme } from "@/components/layout/ThemeProvider";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge, statusVariant } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner, StatusIndicator } from "@/components/ui/primitives";
import type { AgentDecisionTrace, AgentStatusNode, AgentsGraphPayload } from "@/types";

type AgentNodeData = {
  label: string;
  subtitle: string;
  agentKey: string;
  nodeState: AgentStatusNode | null;
  selected: boolean;
  onSelect: (key: string) => void;
};

const AGENT_META: Array<{ key: string; label: string; subtitle: string; x: number; y: number }> = [
  { key: "supervisor", label: "Supervisor Agent", subtitle: "Planning, Routing & Review", x: 300, y: 10 },
  { key: "ingestion", label: "Ingestion Intelligence", subtitle: "Parser Dispatch & Schema Profile", x: 300, y: 135 },
  { key: "log_analysis", label: "Log Analysis Agent", subtitle: "Drain3, Cache & Semantic Novelty", x: 40, y: 270 },
  { key: "metric_intelligence", label: "Metric Intelligence Agent", subtitle: "Windows, Baselines & Isolation Forest", x: 560, y: 270 },
  { key: "correlation", label: "Correlation Agent", subtitle: "Event Graph & Incident Groups", x: 40, y: 420 },
  { key: "prediction", label: "Prediction Agent", subtitle: "Backtested Forecasts & Heuristic Risk", x: 560, y: 420 },
  { key: "recommendation", label: "Recommendation Agent", subtitle: "Playbooks, Preconditions & Gates", x: 300, y: 555 },
  { key: "evidence_insight", label: "Evidence & Insight Agent", subtitle: "Day 1 & 2 Verification + Critic", x: 300, y: 690 },
  { key: "advisor", label: "Conversational Advisor", subtitle: "On-Demand Read-Only Q&A Tools", x: 640, y: 690 },
];

function AgentNodeCard({ data }: NodeProps<Node<AgentNodeData>>) {
  const st = data.nodeState;
  const status = st?.status || "pending";

  const surfaceAccent =
    status === "running"
      ? "border-[var(--accent-soft)] bg-[var(--kpi-blue)]"
      : status === "failed"
      ? "border-[var(--status-error-border)] bg-[var(--status-error-bg)]"
      : status === "skipped"
      ? "border-[var(--border-subtle)] bg-[var(--bg-surface)] opacity-70"
      : "border-[var(--border-strong)] bg-[var(--bg-elevated)]";

  return (
    <div
      onClick={() => data.onSelect(data.agentKey)}
      className={`w-64 cursor-pointer rounded-2xl border p-3.5 text-left transition-all ${surfaceAccent} ${
        data.selected ? "ring-2 ring-[var(--accent-primary)]" : ""
      }`}
    >
      <Handle type="target" position={Position.Top} className="!bg-[var(--text-muted)] !w-2 !h-2" />
      <Handle type="source" position={Position.Bottom} className="!bg-[var(--text-primary)] !w-2 !h-2" />
      <Handle type="source" position={Position.Left} id="left-out" className="!bg-amber-500 !w-2 !h-2" />
      <Handle type="target" position={Position.Left} id="left-in" className="!bg-amber-500 !w-2 !h-2" />
      <Handle type="source" position={Position.Right} id="right-out" className="!bg-amber-500 !w-2 !h-2" />
      <Handle type="target" position={Position.Right} id="right-in" className="!bg-amber-500 !w-2 !h-2" />

      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-xs font-semibold text-[var(--text-primary)] truncate">
            {data.label}
          </div>
          <div className="text-[11px] text-[var(--text-secondary)] truncate">{data.subtitle}</div>
        </div>
        <StatusIndicator status={status} />
      </div>

      <div className="mt-2.5 grid grid-cols-3 gap-1.5 border-t border-[var(--border-subtle)] pt-2 text-[11px] text-[var(--text-secondary)]">
        <div className="tabular-nums">
          Tools:{" "}
          <span className="font-semibold text-[var(--text-primary)]">
            {st?.tool_calls_count ?? 0}
          </span>
        </div>
        <div className="tabular-nums">
          Signals:{" "}
          <span className="font-semibold text-[var(--text-primary)]">
            {st?.findings_count ?? 0}
          </span>
        </div>
        <div className="tabular-nums">
          Time:{" "}
          <span className="font-semibold text-[var(--text-primary)]">
            {st ? `${Math.round(st.duration_ms)}ms` : "—"}
          </span>
        </div>
      </div>

      {st && st.retries > 0 && (
        <div className="mt-2 inline-flex items-center gap-1 rounded-md bg-[var(--status-warning-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--status-warning-fg)]">
          <RotateCcw className="h-3 w-3" />
          Reinvestigated ({st.retries}×)
        </div>
      )}
      {st?.latest_tool && (
        <div className="mt-1.5 truncate font-mono text-[10px] text-[var(--text-muted)]">
          last: {st.latest_tool}
        </div>
      )}
    </div>
  );
}

const nodeTypes = { agentNode: AgentNodeCard };

function OrchestrationContent() {
  const { theme } = useTheme();
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [agentsPayload, setAgentsPayload] = useState<AgentsGraphPayload | null>(null);
  const [traces, setTraces] = useState<AgentDecisionTrace[]>([]);
  const [selectedAgentKey, setSelectedAgentKey] = useState<string>("supervisor");

  const fetchTraceDetails = useCallback(async (runId: string) => {
    try {
      const [ag, tr] = await Promise.all([
        api.getAnalysisAgents(runId),
        api.getAnalysisTrace(runId),
      ]);
      setAgentsPayload(ag);
      setTraces(tr.traces);
    } catch {
      // run may not exist yet
    }
  }, []);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    Promise.all([
      api.getAnalysisAgents(selectedRun.id),
      api.getAnalysisTrace(selectedRun.id),
    ])
      .then(([ag, tr]) => {
        if (!cancelled) {
          setAgentsPayload(ag);
          setTraces(tr.traces);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [selectedRun]);

  useEffect(() => {
    if (!selectedRun) return;
    const isTerminal = [
      "completed",
      "completed_with_limitations",
      "requires_review",
      "failed",
      "cancelled",
    ].includes(selectedRun.status);
    if (isTerminal) return;

    const es = new EventSource(api.getAnalysisEventsUrl(selectedRun.id));
    es.onmessage = () => {
      void fetchTraceDetails(selectedRun.id);
      void reload();
    };
    es.onerror = () => es.close();
    return () => es.close();
  }, [selectedRun, fetchTraceDetails, reload]);

  const nodes: Node<AgentNodeData>[] = useMemo(
    () =>
      AGENT_META.map((m) => ({
        id: m.key,
        type: "agentNode",
        position: { x: m.x, y: m.y },
        data: {
          label: m.label,
          subtitle: m.subtitle,
          agentKey: m.key,
          nodeState:
            m.key === "advisor"
              ? {
                  agent_name: "advisor",
                  status: "active",
                  current_task: "on_demand_qa",
                  latest_tool: "18_read_only_tools",
                  tool_calls_count: 18,
                  duration_ms: 0,
                  findings_count: 0,
                  retries: 0,
                  parallel_group: "interactive",
                  decisions: [],
                }
              : agentsPayload?.agents?.[m.key] ?? null,
          selected: selectedAgentKey === m.key,
          onSelect: (k) => setSelectedAgentKey(k),
        },
      })),
    [agentsPayload, selectedAgentKey]
  );

  const edges: Edge[] = useMemo(() => {
    const ag = agentsPayload?.agents;
    const isWorking = (k: string) => ag?.[k]?.status === "running";
    const metricSkipped = ag?.metric_intelligence?.status === "skipped";
    const corrSkipped = ag?.correlation?.status === "skipped";
    const predSkipped = ag?.prediction?.status === "skipped";
    const recSkipped = ag?.recommendation?.status === "skipped";
    const logReinv = (ag?.log_analysis?.retries ?? 0) > 0;
    const metricReinv = (ag?.metric_intelligence?.retries ?? 0) > 0;
    const corrReinv = (ag?.correlation?.retries ?? 0) > 0;
    const predReinv = (ag?.prediction?.retries ?? 0) > 0;
    const recReinv = (ag?.recommendation?.retries ?? 0) > 0;

    const list: Edge[] = [
      {
        id: "sup-ing",
        source: "supervisor",
        target: "ingestion",
        label: "1. Profile & ingest",
        animated: isWorking("ingestion"),
        style: { stroke: "var(--chart-2)", strokeWidth: 1.75 },
        labelStyle: { fill: "var(--text-primary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        labelBgPadding: [6, 3] as [number, number],
        markerEnd: { type: MarkerType.ArrowClosed, color: "#95a4fc" },
      },
      {
        id: "ing-log",
        source: "ingestion",
        target: "log_analysis",
        label: "2a. Log events",
        animated: isWorking("log_analysis"),
        style: { stroke: "var(--chart-1)", strokeWidth: 1.75 },
        labelStyle: { fill: "var(--text-primary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        labelBgPadding: [6, 3] as [number, number],
        markerEnd: { type: MarkerType.ArrowClosed, color: "#64748b" },
      },
      {
        id: "ing-met",
        source: "ingestion",
        target: "metric_intelligence",
        label: metricSkipped ? "2b. Skipped (no ts)" : "2b. Metric & ML",
        animated: isWorking("metric_intelligence"),
        style: {
          stroke: metricSkipped ? "#d97706" : "var(--chart-1)",
          strokeDasharray: metricSkipped ? "5 4" : undefined,
          strokeWidth: 1.75,
        },
        labelStyle: { fill: metricSkipped ? "#b45309" : "var(--text-primary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        labelBgPadding: [6, 3] as [number, number],
        markerEnd: { type: MarkerType.ArrowClosed, color: metricSkipped ? "#d97706" : "#64748b" },
      },
      {
        id: "log-corr",
        source: "log_analysis",
        target: "correlation",
        label: corrSkipped ? "3a. Skipped" : "3a. Correlate",
        animated: isWorking("correlation"),
        style: { stroke: corrSkipped ? "#d97706" : "var(--chart-2)", strokeDasharray: corrSkipped ? "5 4" : undefined, strokeWidth: 1.75 },
        labelStyle: { fill: "var(--text-primary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#95a4fc" },
      },
      {
        id: "met-pred",
        source: "metric_intelligence",
        target: "prediction",
        label: predSkipped ? "3b. Abstained" : "3b. Forecast & Risk",
        animated: isWorking("prediction"),
        style: { stroke: predSkipped ? "#d97706" : "var(--chart-2)", strokeDasharray: predSkipped ? "5 4" : undefined, strokeWidth: 1.75 },
        labelStyle: { fill: "var(--text-primary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#95a4fc" },
      },
      {
        id: "corr-rec",
        source: "correlation",
        target: "recommendation",
        label: recSkipped ? "4a. Skipped" : "4a. Incidents",
        animated: isWorking("recommendation"),
        style: { stroke: recSkipped ? "#d97706" : "var(--chart-4)", strokeWidth: 1.75 },
        labelStyle: { fill: "var(--text-primary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#64748b" },
      },
      {
        id: "pred-rec",
        source: "prediction",
        target: "recommendation",
        label: recSkipped ? "4b. Skipped" : "4b. Risk signals",
        animated: isWorking("recommendation"),
        style: { stroke: recSkipped ? "#d97706" : "var(--chart-4)", strokeWidth: 1.75 },
        labelStyle: { fill: "var(--text-primary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#64748b" },
      },
      {
        id: "rec-ev",
        source: "recommendation",
        target: "evidence_insight",
        label: "5. Independent review",
        animated: isWorking("evidence_insight"),
        style: { stroke: "var(--chart-5)", strokeWidth: 1.75 },
        labelStyle: { fill: "var(--text-primary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#94a3b8" },
      },
      {
        id: "ev-adv",
        source: "evidence_insight",
        sourceHandle: "right-out",
        target: "advisor",
        targetHandle: "left-in",
        label: "Interactive Q&A",
        style: { stroke: "var(--chart-3)", strokeDasharray: "4 4", strokeWidth: 1.5 },
        labelStyle: { fill: "var(--text-secondary)", fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: "var(--bg-elevated)", fillOpacity: 0.92 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#64748b" },
      },
    ];

    if (logReinv) {
      list.push({
        id: "ev-reinv-log",
        source: "evidence_insight",
        sourceHandle: "left-out",
        target: "log_analysis",
        targetHandle: "left-in",
        label: "Reinvestigated",
        style: { stroke: "#d97706", strokeDasharray: "6 4", strokeWidth: 2 },
        labelStyle: { fill: "#b45309", fontSize: 10 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#d97706" },
      });
    }
    if (metricReinv) {
      list.push({
        id: "ev-reinv-met",
        source: "evidence_insight",
        sourceHandle: "right-out",
        target: "metric_intelligence",
        targetHandle: "right-in",
        label: "Reinvestigated",
        style: { stroke: "#d97706", strokeDasharray: "6 4", strokeWidth: 2 },
        labelStyle: { fill: "#b45309", fontSize: 10 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#d97706" },
      });
    }
    if (corrReinv || predReinv || recReinv) {
      const target = corrReinv ? "correlation" : predReinv ? "prediction" : "recommendation";
      list.push({
        id: "ev-reinv-day2",
        source: "evidence_insight",
        sourceHandle: "left-out",
        target,
        targetHandle: "left-in",
        label: "Day 2 Reinvestigated",
        style: { stroke: "#d97706", strokeDasharray: "6 4", strokeWidth: 2 },
        labelStyle: { fill: "#b45309", fontSize: 10 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "#d97706" },
      });
    }

    return list;
  }, [agentsPayload]);

  const selectedTraces = useMemo(
    () => traces.filter((t) => t.agent_name === selectedAgentKey),
    [traces, selectedAgentKey]
  );

  const selectedAgentMeta = AGENT_META.find((m) => m.key === selectedAgentKey);

  return (
    <div>
      <AnalysisHeaderBar
        title="Agent Orchestration"
        subtitle="LangGraph workflow state, parallel execution branches, conditional routing, and sanitized tool traces."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          if (selectedRun) void fetchTraceDetails(selectedRun.id);
        }}
        onCancelRun={
          selectedRun
            ? () => void api.cancelAnalysisRun(selectedRun.id).then(() => reload())
            : undefined
        }
      />

      {error && <ErrorBanner message={error} />}

      {!loading && !selectedRun ? (
        <EmptyState
          title="No analysis run selected"
          description="Start an analysis run under Analysis Runs to inspect live agent orchestration and tool traces."
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-12">
          <Card className="lg:col-span-7">
            <CardHeader>
              <CardTitle>Supervisor–Specialist Workflow</CardTitle>
              <CardDescription>
                Select any node to inspect execution attempts, routing decisions, and verified tool calls
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="h-[640px] w-full overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
                <ReactFlow
                  nodes={nodes}
                  edges={edges}
                  nodeTypes={nodeTypes}
                  className={theme}
                  fitView
                  fitViewOptions={{ padding: 0.16 }}
                  proOptions={{ hideAttribution: true }}
                  style={{ backgroundColor: "var(--bg-canvas)" }}
                >
                  <Background color="var(--chart-grid)" gap={20} size={1} />
                  <Controls position="bottom-left" />
                </ReactFlow>
              </div>
            </CardContent>
          </Card>

          <Card className="lg:col-span-5">
            <CardHeader className="border-b border-[var(--border-subtle)] pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="flex items-center gap-2">
                  <Cpu className="h-4 w-4 text-[var(--text-secondary)]" />
                  {selectedAgentMeta?.label || selectedAgentKey}
                </CardTitle>
                <Badge variant={statusVariant(agentsPayload?.agents?.[selectedAgentKey]?.status)}>
                  {agentsPayload?.agents?.[selectedAgentKey]?.status || "pending"}
                </Badge>
              </div>
              <CardDescription>{selectedAgentMeta?.subtitle}</CardDescription>
            </CardHeader>

            <CardContent className="max-h-[640px] space-y-4 overflow-y-auto pt-4">
              {selectedAgentKey === "advisor" ? (
                <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4 text-xs">
                  <div className="font-semibold text-[var(--text-primary)]">
                    Interactive Conversational AI Advisor
                  </div>
                  <p className="leading-relaxed text-[var(--text-secondary)]">
                    Operates as a dedicated on-demand workflow over persisted run artifacts without
                    re-running heavy ingestion or mining pipelines. Backed by 18 read-only tools.
                  </p>
                  <a
                    href={`/analysis/advisor?runId=${encodeURIComponent(selectedRun?.id || "")}`}
                    className="inline-flex items-center rounded-lg bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-medium text-[var(--accent-primary-fg)]"
                  >
                    Open AI Advisor Workspace
                  </a>
                </div>
              ) : selectedTraces.length === 0 ? (
                <div className="rounded-xl border border-dashed border-[var(--border-subtle)] py-10 text-center text-xs text-[var(--text-muted)]">
                  No execution trace recorded for this agent yet.
                </div>
              ) : (
                selectedTraces.map((tr, idx) => (
                  <div
                    key={tr.id}
                    className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 text-xs"
                  >
                    <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-2">
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] font-semibold tabular-nums">
                          Attempt #{idx + 1}
                        </span>
                        {tr.retry_attempt > 0 && (
                          <Badge variant="warning">Retry #{tr.retry_attempt}</Badge>
                        )}
                        {tr.parallel_group && <Badge variant="muted">{tr.parallel_group}</Badge>}
                      </div>
                      <span className="inline-flex items-center gap-1 text-[11px] tabular-nums text-[var(--text-muted)]">
                        <Clock className="h-3 w-3" />
                        {Math.round(tr.latency_ms)} ms
                      </span>
                    </div>

                    <p className="leading-relaxed text-[var(--text-primary)]">{tr.decision_summary}</p>

                    {tr.llm_model && (
                      <div className="text-[11px] tabular-nums text-[var(--text-secondary)]">
                        Model: {tr.llm_model}
                        {tr.total_tokens !== null ? ` (${tr.total_tokens} tokens)` : ""}
                      </div>
                    )}

                    {tr.evidence_requested && tr.evidence_requested.length > 0 && (
                      <div className="rounded-lg border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] p-2.5 text-[11px] text-[var(--status-warning-fg)]">
                        <div className="font-semibold">Reinvestigation Request:</div>
                        <pre className="mt-1 whitespace-pre-wrap font-mono text-[10px]">
                          {JSON.stringify(tr.evidence_requested, null, 2)}
                        </pre>
                      </div>
                    )}

                    {tr.tool_calls && tr.tool_calls.length > 0 && (
                      <div className="space-y-1.5">
                        <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--text-secondary)]">
                          <Wrench className="h-3 w-3" />
                          Tool Activity ({tr.tool_calls.length})
                        </div>
                        {tr.tool_calls.map((tc, j) => (
                          <details
                            key={tc.id || `${tr.id}-tc-${j}`}
                            className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-2"
                          >
                            <summary className="flex cursor-pointer items-center justify-between font-mono text-[11px] text-[var(--text-primary)]">
                              <span className="flex items-center gap-1.5">
                                {tc.status === "completed" || tc.status === "success" ? (
                                  <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                                ) : (
                                  <AlertCircle className="h-3 w-3 text-rose-600" />
                                )}
                                {tc.tool_name}
                              </span>
                              <span className="tabular-nums text-[var(--text-muted)]">
                                {Math.round(tc.latency_ms)}ms
                              </span>
                            </summary>
                            <div className="mt-2 space-y-1.5 border-t border-[var(--border-subtle)] pt-2 text-[10px]">
                              <div className="text-[var(--text-muted)]">Sanitized Arguments:</div>
                              <pre className="overflow-x-auto rounded bg-[var(--bg-canvas)] p-2 font-mono">
                                {JSON.stringify(tc.sanitized_args, null, 2)}
                              </pre>
                              <div className="text-[var(--text-muted)]">Output Summary:</div>
                              <pre className="overflow-x-auto rounded bg-[var(--bg-canvas)] p-2 font-mono">
                                {JSON.stringify(tc.output_summary, null, 2)}
                              </pre>
                            </div>
                          </details>
                        ))}
                      </div>
                    )}
                  </div>
                ))
              )}

              <div className="border-t border-[var(--border-subtle)] pt-3">
                <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-[var(--text-secondary)]">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Execution Timeline ({traces.length} steps)
                </div>
                <div className="space-y-1.5 text-[11px]">
                  {traces.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => setSelectedAgentKey(t.agent_name)}
                      className="flex w-full items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-left hover:bg-[var(--bg-muted)] cursor-pointer"
                    >
                      <span className="font-medium">
                        {t.agent_name}
                        {t.retry_attempt > 0 ? ` (retry ${t.retry_attempt})` : ""}
                      </span>
                      <span className="tabular-nums text-[var(--text-muted)]">
                        {Math.round(t.latency_ms)}ms
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}

export default function LiveOrchestrationPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-[var(--text-muted)]">Loading workflow...</div>}>
      <OrchestrationContent />
    </Suspense>
  );
}
