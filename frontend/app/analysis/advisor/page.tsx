"use client";

import React, { Suspense, useEffect, useRef, useState } from "react";
import { MessageSquare, Send, Bot, User, Loader2 } from "lucide-react";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner } from "@/components/ui/primitives";

type Message = {
  role: "user" | "assistant";
  content: string;
  context?: { anomalies_count: number; predictions_count: number; recommendations_count: number };
};

const SUGGESTED_QUERIES = [
  "What are the most critical anomalies detected?",
  "Which service has the highest risk of failure?",
  "What should I do first to prevent an incident?",
  "Explain the evidence for the top prediction.",
  "What's the estimated time to failure?",
];

function AdvisorContent() {
  const { runs, selectedRun, loading, error, reload, selectRun } = useSelectedAnalysisRun();
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    if (selectedRun) {
      setMessages([]);
      setSendError(null);
    }
  }, [selectedRun?.id]);

  async function sendMessage(query: string) {
    if (!selectedRun || !query.trim() || sending) return;
    const userMsg: Message = { role: "user", content: query.trim() };
    setMessages((m) => [...m, userMsg]);
    setInput("");
    setSending(true);
    setSendError(null);
    try {
      const res = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"}/api/v1/analysis/runs/${selectedRun.id}/advisor`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query: query.trim() }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Request failed");
      setMessages((m) => [...m, { role: "assistant", content: data.answer, context: data.context_used }]);
    } catch (e) {
      setSendError(String(e));
      setMessages((m) => m.slice(0, -1));
    } finally {
      setSending(false);
    }
  }

  return (
    <div>
      <AnalysisHeaderBar
        title="AI Advisor"
        subtitle="Ask natural language questions about your logs, anomalies, predictions, and what to do next."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => { void reload(); }}
      />

      {error && <ErrorBanner message={error} />}

      {!loading && !selectedRun ? (
        <EmptyState title="No analysis run selected" description="Select an analysis run to start chatting with the AI Advisor." />
      ) : (
        <div className="grid gap-6 lg:grid-cols-12">
          <Card className="lg:col-span-8 flex flex-col" style={{ minHeight: "600px" }}>
            <CardHeader className="border-b border-[var(--border-subtle)] pb-3">
              <div className="flex items-center gap-2">
                <Bot className="h-5 w-5 text-[var(--accent-primary)]" />
                <CardTitle>Chat with LogPulse Advisor</CardTitle>
              </div>
              <CardDescription>Powered by Mistral AI with live analysis context</CardDescription>
            </CardHeader>

            <CardContent className="flex flex-1 flex-col pt-4" style={{ minHeight: 0 }}>
              <div className="flex-1 overflow-y-auto space-y-4 pr-1" style={{ minHeight: 0, maxHeight: "420px" }}>
                {messages.length === 0 && (
                  <div className="flex flex-col items-center justify-center py-12 text-center gap-3">
                    <MessageSquare className="h-10 w-10 text-[var(--text-muted)]" />
                    <p className="text-xs text-[var(--text-muted)]">Ask anything about the analysis results.</p>
                  </div>
                )}
                {messages.map((msg, i) => (
                  <div key={i} className={`flex gap-3 ${msg.role === "user" ? "flex-row-reverse" : ""}`}>
                    <div className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-bold ${msg.role === "user" ? "bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]" : "bg-[var(--bg-muted)] text-[var(--text-secondary)]"}`}>
                      {msg.role === "user" ? <User className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
                    </div>
                    <div className={`max-w-[80%] rounded-2xl px-3.5 py-2.5 text-xs leading-relaxed ${msg.role === "user" ? "bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]" : "bg-[var(--bg-surface)] border border-[var(--border-subtle)] text-[var(--text-primary)]"}`}>
                      <p className="whitespace-pre-wrap">{msg.content}</p>
                      {msg.context && (
                        <p className="mt-1.5 text-[10px] opacity-70">
                          Context: {msg.context.anomalies_count} anomalies · {msg.context.predictions_count} predictions · {msg.context.recommendations_count} recommendations
                        </p>
                      )}
                    </div>
                  </div>
                ))}
                {sending && (
                  <div className="flex gap-3">
                    <div className="flex h-7 w-7 items-center justify-center rounded-full bg-[var(--bg-muted)]">
                      <Bot className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
                    </div>
                    <div className="rounded-2xl bg-[var(--bg-surface)] border border-[var(--border-subtle)] px-3.5 py-2.5">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--text-muted)]" />
                    </div>
                  </div>
                )}
                <div ref={bottomRef} />
              </div>

              {sendError && <p className="mt-2 text-xs text-rose-600">{sendError}</p>}

              <div className="mt-4 flex gap-2 border-t border-[var(--border-subtle)] pt-4">
                <input
                  type="text"
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void sendMessage(input); } }}
                  placeholder="Ask about anomalies, predictions, what to do next..."
                  disabled={sending || !selectedRun}
                  className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none disabled:opacity-50"
                />
                <button
                  onClick={() => void sendMessage(input)}
                  disabled={sending || !input.trim() || !selectedRun}
                  className="flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--accent-primary)] text-[var(--accent-primary-fg)] transition-opacity hover:opacity-90 disabled:opacity-40"
                >
                  <Send className="h-3.5 w-3.5" />
                </button>
              </div>
            </CardContent>
          </Card>

          <div className="lg:col-span-4 space-y-4">
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm">Suggested Questions</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2">
                {SUGGESTED_QUERIES.map((q) => (
                  <button
                    key={q}
                    onClick={() => void sendMessage(q)}
                    disabled={sending || !selectedRun}
                    className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2.5 text-left text-[11px] text-[var(--text-secondary)] transition-colors hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)] disabled:opacity-50"
                  >
                    {q}
                  </button>
                ))}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}

export default function AdvisorPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-[var(--text-muted)]">Loading advisor...</div>}>
      <AdvisorContent />
    </Suspense>
  );
}
