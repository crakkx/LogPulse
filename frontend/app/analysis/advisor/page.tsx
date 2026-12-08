"use client";

import React, { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  CheckCircle2,
  Database,
  Info,
  MessageSquare,
  Plus,
  Send,
  Wrench,
} from "lucide-react";
import { api } from "@/lib/api";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner, LoadingState } from "@/components/ui/primitives";
import { formatDateTime } from "@/lib/utils";
import type { AdvisorMessageItem, AdvisorSessionItem } from "@/types";

const SUGGESTED_QUESTIONS = [
  "Why is nova-api experiencing errors?",
  "Which services are currently at risk?",
  "What incidents were detected and why were anomalies correlated?",
  "Show the timeline leading to the correlated failure.",
  "What action should I take first?",
  "Why is CPU usage high?",
  "Compare current latency or error rate with baseline.",
];

function AdvisorContent() {
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [sessions, setSessions] = useState<AdvisorSessionItem[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string>("");
  const [messages, setMessages] = useState<AdvisorMessageItem[]>([]);
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [sessError, setSessError] = useState<string | null>(null);

  const loadSessionMessages = useCallback(async (sessionId: string) => {
    try {
      const full = await api.getAdvisorSessionMessages(sessionId);
      setMessages(full.messages || []);
    } catch {
      setMessages([]);
    }
  }, []);

  const ensureAndLoadSessions = useCallback(
    async (runId: string) => {
      try {
        const list = await api.listAdvisorSessions(runId);
        if (list.length > 0) {
          setSessions(list);
          const sid = list[0].id;
          setActiveSessionId(sid);
          await loadSessionMessages(sid);
        } else {
          const created = await api.createAdvisorSession({ analysis_run_id: runId });
          setSessions([created]);
          setActiveSessionId(created.id);
          setMessages([]);
        }
        setSessError(null);
      } catch (e) {
        setSessError(e instanceof Error ? e.message : "Failed to initialize Advisor session");
      }
    },
    [loadSessionMessages]
  );

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    api
      .listAdvisorSessions(selectedRun.id)
      .then(async (list) => {
        if (cancelled) return;
        if (list.length > 0) {
          setSessions(list);
          const sid = list[0].id;
          setActiveSessionId(sid);
          const full = await api.getAdvisorSessionMessages(sid);
          if (!cancelled) setMessages(full.messages || []);
        } else {
          const created = await api.createAdvisorSession({ analysis_run_id: selectedRun.id });
          if (cancelled) return;
          setSessions([created]);
          setActiveSessionId(created.id);
          setMessages([]);
        }
        setSessError(null);
      })
      .catch((e) => {
        if (!cancelled) setSessError(e instanceof Error ? e.message : "Failed to initialize Advisor session");
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun]);

  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  const _keepHelperRef = ensureAndLoadSessions;

  const handleNewSession = async () => {
    if (!selectedRun) return;
    try {
      const created = await api.createAdvisorSession({ analysis_run_id: selectedRun.id });
      setSessions((prev) => [created, ...prev]);
      setActiveSessionId(created.id);
      setMessages([]);
    } catch (e) {
      setSessError(e instanceof Error ? e.message : "Could not create session");
    }
  };

  const handleAsk = async (qText: string) => {
    const clean = qText.trim();
    if (!clean || !activeSessionId || sending) return;
    setSending(true);
    setQuestion("");
    setSessError(null);
    try {
      await api.sendAdvisorMessage(activeSessionId, clean);
      await loadSessionMessages(activeSessionId);
    } catch (e) {
      setSessError(e instanceof Error ? e.message : "Failed to query Advisor");
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="space-y-6">
      <AnalysisHeaderBar
        title="Conversational AI Advisor"
        subtitle="Read-only operational assistant grounded in persisted run artifacts, tool calls, and original log IDs."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          if (activeSessionId) void loadSessionMessages(activeSessionId);
        }}
      />

      {(error || sessError) && <ErrorBanner message={error || sessError || ""} />}

      {loading && !selectedRun ? (
        <LoadingState rows={3} />
      ) : !selectedRun ? (
        <EmptyState
          icon={MessageSquare}
          title="No analysis run available"
          description="Complete a Day 1 or Day 2 investigation first to ask evidence-grounded operational questions."
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-12">
          {/* Left Context & Sessions Panel */}
          <div className="space-y-4 lg:col-span-4">
            <Card>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-3">
                <div>
                  <CardTitle>Run Isolation & Context</CardTitle>
                  <CardDescription>
                    Scoped strictly to <span className="font-medium">{selectedRun.dataset}</span> / {selectedRun.run_id}
                  </CardDescription>
                </div>
                <Button size="sm" variant="secondary" onClick={() => void handleNewSession()}>
                  <Plus className="h-3.5 w-3.5" />
                  New Chat
                </Button>
              </CardHeader>
              <CardContent className="space-y-2 text-[11px]">
                <div className="flex flex-wrap gap-1.5">
                  <Badge variant="default">{selectedRun.verified_anomalies} anomalies</Badge>
                  <Badge variant="accent">{selectedRun.correlated_incidents ?? 0} incidents</Badge>
                  <Badge variant="teal">{selectedRun.predicted_risks ?? 0} risks</Badge>
                </div>
                {selectedRun.cutoff_timestamp && (
                  <div className="rounded-lg border border-[var(--status-info-border)] bg-[var(--status-info-bg)] px-2.5 py-1.5 text-[var(--status-info-fg)]">
                    Replay Isolation Active: strictly &le; {selectedRun.cutoff_timestamp}
                  </div>
                )}
                {sessions.length > 0 && (
                  <div className="pt-2 space-y-1">
                    <div className="font-semibold text-[var(--text-secondary)]">Sessions</div>
                    {sessions.slice(0, 5).map((s) => (
                      <button
                        key={s.id}
                        type="button"
                        onClick={() => {
                          setActiveSessionId(s.id);
                          void loadSessionMessages(s.id);
                        }}
                        className={`w-full rounded-lg px-2.5 py-1.5 text-left transition-colors cursor-pointer ${
                          s.id === activeSessionId
                            ? "bg-[var(--bg-muted)] font-medium text-[var(--text-primary)]"
                            : "text-[var(--text-secondary)] hover:bg-[var(--bg-muted)]"
                        }`}
                      >
                        <div className="truncate">{s.title}</div>
                        <div className="text-[10px] text-[var(--text-muted)]">
                          {formatDateTime(s.created_at)}
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Suggested Questions</CardTitle>
                <CardDescription>Click any prompt to query run tools directly</CardDescription>
              </CardHeader>
              <CardContent className="space-y-1.5">
                {SUGGESTED_QUESTIONS.map((q) => (
                  <button
                    key={q}
                    type="button"
                    disabled={sending}
                    onClick={() => void handleAsk(q)}
                    className="w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-left text-xs text-[var(--text-primary)] hover:bg-[var(--bg-muted)] transition-colors cursor-pointer disabled:opacity-50"
                  >
                    {q}
                  </button>
                ))}
              </CardContent>
            </Card>
          </div>

          {/* Right Conversation Thread */}
          <Card className="flex flex-col lg:col-span-8">
            <CardHeader className="border-b border-[var(--border-subtle)] pb-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Database className="h-4 w-4 text-[var(--text-secondary)]" />
                  <CardTitle>Operational Thread</CardTitle>
                </div>
                <span className="text-[11px] text-[var(--text-muted)]">Read-only evidence synthesis</span>
              </div>
            </CardHeader>

            <CardContent className="flex flex-1 flex-col justify-between gap-4 pt-4">
              <div className="max-h-[540px] space-y-4 overflow-y-auto pr-1">
                {messages.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-[var(--border-subtle)] py-16 text-center text-xs text-[var(--text-muted)]">
                    Ask a question about {selectedRun.dataset} anomalies, correlated incidents, forecasts, or diagnostics.
                  </div>
                ) : (
                  messages.map((m) => (
                    <div
                      key={m.id}
                      className={`rounded-2xl border p-4 text-xs ${
                        m.role === "user"
                          ? "ml-10 border-[var(--border-subtle)] bg-[var(--kpi-blue)]"
                          : "mr-4 border-[var(--border-subtle)] bg-[var(--bg-canvas)]"
                      }`}
                    >
                      <div className="mb-1.5 flex items-center justify-between text-[11px] text-[var(--text-secondary)]">
                        <span className="font-semibold text-[var(--text-primary)]">
                          {m.role === "user" ? "Operator" : "LogPulse Advisor"}
                        </span>
                        <span className="tabular-nums">
                          {m.llm_model ? `${m.llm_model} · ` : ""}
                          {m.latency_ms > 0 ? `${Math.round(m.latency_ms)}ms` : ""}
                        </span>
                      </div>

                      <div className="whitespace-pre-wrap leading-relaxed text-[var(--text-primary)]">
                        {m.content.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((seg, idx) => {
                          if (seg.startsWith("**") && seg.endsWith("**") && seg.length > 4) {
                            return (
                              <strong key={idx} className="font-semibold text-[var(--text-primary)]">
                                {seg.slice(2, -2)}
                              </strong>
                            );
                          }
                          if (seg.startsWith("`") && seg.endsWith("`") && seg.length > 2) {
                            return (
                              <code
                                key={idx}
                                className="rounded bg-[var(--bg-surface)] px-1 py-0.5 font-mono text-[11px] border border-[var(--border-subtle)]"
                              >
                                {seg.slice(1, -1)}
                              </code>
                            );
                          }
                          return <React.Fragment key={idx}>{seg}</React.Fragment>;
                        })}
                      </div>

                      {m.unavailable_info && m.unavailable_info.length > 0 && (
                        <div className="mt-3 flex items-start gap-2 rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] p-2.5 text-[11px] text-[var(--status-warning-fg)]">
                          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                          <div>{m.unavailable_info.join(" ")}</div>
                        </div>
                      )}

                      {m.tool_calls && m.tool_calls.length > 0 && (
                        <details className="mt-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2">
                          <summary className="flex cursor-pointer items-center justify-between text-[11px] font-medium text-[var(--text-secondary)]">
                            <span className="inline-flex items-center gap-1.5">
                              <Wrench className="h-3 w-3" />
                              Tool Calls Executed ({m.tool_calls.length})
                            </span>
                            <span className="tabular-nums">
                              {m.tool_calls.map((t) => t.tool_name).join(", ")}
                            </span>
                          </summary>
                          <div className="mt-2 space-y-1.5 border-t border-[var(--border-subtle)] pt-2">
                            {m.tool_calls.map((tc, i) => (
                              <div key={i} className="flex items-center justify-between text-[11px] font-mono">
                                <span className="inline-flex items-center gap-1.5">
                                  {tc.status === "success" ? (
                                    <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                                  ) : (
                                    <AlertCircle className="h-3 w-3 text-rose-600" />
                                  )}
                                  {tc.tool_name}({JSON.stringify(tc.sanitized_args)})
                                </span>
                                <span className="tabular-nums text-[var(--text-muted)]">
                                  {Math.round(tc.latency_ms)}ms
                                </span>
                              </div>
                            ))}
                          </div>
                        </details>
                      )}

                      {m.cited_evidence &&
                        ((m.cited_evidence.incident_ids?.length || 0) > 0 ||
                          (m.cited_evidence.anomaly_ids?.length || 0) > 0 ||
                          (m.cited_evidence.prediction_ids?.length || 0) > 0 ||
                          (m.cited_evidence.recommendation_ids?.length || 0) > 0 ||
                          (m.cited_evidence.log_ids?.length || 0) > 0) && (
                          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-[var(--border-subtle)] pt-2.5 text-[10px]">
                            <span className="text-[var(--text-muted)]">Cited Evidence:</span>
                            {(m.cited_evidence.incident_ids || []).map((iid) => (
                              <Link
                                key={iid}
                                href={`/analysis/correlations?runId=${encodeURIComponent(selectedRun.id)}`}
                              >
                                <Badge variant="accent" className="font-mono hover:underline">
                                  {iid}
                                </Badge>
                              </Link>
                            ))}
                            {(m.cited_evidence.anomaly_ids || []).map((aid) => (
                              <Link
                                key={aid}
                                href={`/analysis/anomalies/${encodeURIComponent(aid)}?runId=${encodeURIComponent(selectedRun.id)}`}
                              >
                                <Badge variant="warning" className="font-mono hover:underline">
                                  {aid}
                                </Badge>
                              </Link>
                            ))}
                            {(m.cited_evidence.prediction_ids || []).map((pid) => (
                              <Link
                                key={pid}
                                href={`/analysis/predictions?runId=${encodeURIComponent(selectedRun.id)}`}
                              >
                                <Badge variant="teal" className="font-mono hover:underline">
                                  {pid}
                                </Badge>
                              </Link>
                            ))}
                            {(m.cited_evidence.recommendation_ids || []).map((rid) => (
                              <Link
                                key={rid}
                                href={`/analysis/recommendations?runId=${encodeURIComponent(selectedRun.id)}`}
                              >
                                <Badge variant="default" className="font-mono hover:underline">
                                  {rid}
                                </Badge>
                              </Link>
                            ))}
                            {(m.cited_evidence.log_ids || []).slice(0, 6).map((lid) => (
                              <code key={lid} className="rounded bg-[var(--bg-muted)] px-1.5 py-0.5 font-mono">
                                {lid}
                              </code>
                            ))}
                          </div>
                        )}
                    </div>
                  ))
                )}
              </div>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void handleAsk(question);
                }}
                className="flex items-center gap-2 border-t border-[var(--border-subtle)] pt-3"
              >
                <Input
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder={`Ask about ${selectedRun.dataset} incidents, predictions, logs, or recommendations...`}
                  disabled={sending || !activeSessionId}
                  className="flex-1"
                />
                <Button type="submit" size="sm" disabled={sending || !question.trim() || !activeSessionId}>
                  <Send className="h-3.5 w-3.5" />
                  {sending ? "Querying..." : "Ask"}
                </Button>
              </form>
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}

export default function AdvisorPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-[var(--text-muted)]">Loading AI Advisor...</div>}>
      <AdvisorContent />
    </Suspense>
  );
}
