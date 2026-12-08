"use client";

import React, { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Bot, Send, Wrench } from "lucide-react";
import { Day2Shell } from "@/components/day2/Day2Shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { day2Fetch, type Day2Summary } from "@/lib/day2";

type ToolUse = { tool: string; args: Record<string, unknown>; source: string; ms: number };
type Msg = {
  role: "user" | "assistant";
  content: string;
  evidence?: string[];
  tools_used?: ToolUse[];
  mode?: string;
  intents?: string[];
  unsupported_citations_removed?: string[];
};

const SUGGESTED = [
  "What incidents were detected and why?",
  "Which services are currently at risk?",
  "What action should I take first?",
  "Why is CPU usage high?",
  "Compare latency with its baseline",
  "Explain how the prediction was generated",
];

function evidenceHref(id: string, runId: string): string | null {
  if (id.startsWith("INC-")) return `/analysis/day2/incidents?runId=${runId}&incident=${id}`;
  if (id.startsWith("PRED-")) return `/analysis/day2/predictions?runId=${runId}`;
  if (id.startsWith("REC-") || id.startsWith("PLAN-")) return `/analysis/day2/recommendations?runId=${runId}`;
  if (id.startsWith("ANM-")) return `/analysis/anomalies?runId=${runId}`;
  return null;
}

function Chat({ runId, summary }: { runId: string; summary: Day2Summary }) {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [useLlm, setUseLlm] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    day2Fetch<{ session_id: string }>("/advisor/sessions", { method: "POST", body: JSON.stringify({ analysis_run_id: runId }) })
      .then((s) => {
        if (!cancelled) {
          setSessionId(s.session_id);
          setMessages([]);
        }
      })
      .catch((e) => {
        if (!cancelled) setErr(e instanceof Error ? e.message : "Could not start advisor session");
      });
    return () => {
      cancelled = true;
    };
  }, [runId]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [messages, busy]);

  const ask = async (q: string) => {
    const question = q.trim();
    if (!question) {
      setErr("Type a question first");
      return;
    }
    if (!sessionId) return;
    setErr(null);
    setMessages((m) => [...m, { role: "user", content: question }]);
    setInput("");
    setBusy(true);
    try {
      const res = await day2Fetch<Msg & { answer: string }>(`/advisor/sessions/${sessionId}/messages`, {
        method: "POST",
        body: JSON.stringify({ question, use_llm: useLlm }),
      });
      setMessages((m) => [...m, { ...res, role: "assistant", content: res.answer }]);
    } catch (e) {
      setMessages((m) => [...m, { role: "assistant", content: e instanceof Error ? e.message : "Advisor failed", mode: "error" }]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid gap-5 xl:grid-cols-12">
      <Card className="xl:col-span-8">
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><Bot className="h-4 w-4" /> Advisor agent</CardTitle>
          <CardDescription>
            Read-only, scoped to {summary.dataset}/{summary.day1_run_label}. A router pre-loads the relevant data, the LLM can call more tools, and every answer cites ids.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="mb-3 flex flex-wrap gap-2">
            {SUGGESTED.map((s) => (
              <button key={s} disabled={busy || !sessionId} onClick={() => void ask(s)}
                className="rounded-full border border-[var(--border-subtle)] px-3 py-1 text-[11px] text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] disabled:opacity-50">
                {s}
              </button>
            ))}
          </div>
          <div className="h-[520px] space-y-3 overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-muted)] p-3">
            {messages.length === 0 && <p className="text-[11px] text-[var(--text-muted)]">Ask anything about this run.</p>}
            {messages.map((m, i) => (
              <div key={i} className={m.role === "user" ? "text-right" : "text-left"}>
                <div className={`inline-block max-w-[92%] whitespace-pre-wrap rounded-xl px-3 py-2 text-left text-xs ${
                  m.role === "user" ? "bg-[var(--accent-primary)] text-[var(--accent-primary-fg)]" : "border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)]"}`}>
                  {m.content}
                  {m.role === "assistant" && m.mode !== "error" && (
                    <div className="mt-2 space-y-1">
                      <div className="flex flex-wrap gap-1">
                        {m.mode && <Badge variant={m.mode === "llm" ? "teal" : "muted"}>{m.mode === "llm" ? "LLM + tools" : "rules (no LLM)"}</Badge>}
                        {(m.evidence || []).slice(0, 10).map((e) => {
                          const href = evidenceHref(e, runId);
                          return href ? (
                            <Link key={e} href={href}><Badge variant="accent">{e}</Badge></Link>
                          ) : (
                            <Badge key={e} variant="accent">{e}</Badge>
                          );
                        })}
                      </div>
                      {(m.tools_used || []).length > 0 && (
                        <div className="flex flex-wrap items-center gap-1 text-[10.5px] text-[var(--text-muted)]">
                          <Wrench className="h-3 w-3" />
                          {(m.tools_used || []).map((t, j) => <span key={j}>{t.tool}{t.source === "llm" ? "*" : ""}{j < (m.tools_used || []).length - 1 ? " ·" : ""}</span>)}
                        </div>
                      )}
                      {(m.unsupported_citations_removed || []).length > 0 && (
                        <div className="text-[10.5px] text-[var(--text-muted)]">Removed unsupported citations: {(m.unsupported_citations_removed || []).join(", ")}</div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            ))}
            {busy && <p className="text-[11px] text-[var(--text-muted)]">Advisor is checking the evidence…</p>}
            <div ref={endRef} />
          </div>
          <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); void ask(input); }}>
            <input value={input} onChange={(e) => { setInput(e.target.value); if (err) setErr(null); }}
              placeholder="e.g. Why were INC-001's anomalies correlated?"
              className="h-9 flex-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 text-xs text-[var(--text-primary)]" />
            <label className="flex items-center gap-1 text-[11px] text-[var(--text-secondary)]">
              <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} /> LLM
            </label>
            <Button type="submit" size="sm" disabled={busy || !sessionId}><Send className="h-3.5 w-3.5" /> Ask</Button>
          </form>
          {err && <p className="mt-1 text-[11px] text-[var(--status-error-fg)]">{err}</p>}
        </CardContent>
      </Card>
      <Card className="xl:col-span-4">
        <CardHeader>
          <CardTitle>How it answers</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-[11px] text-[var(--text-secondary)]">
          <p>1. A keyword router guesses the topic (incident, risk, action, metric…) and pre-fetches only that data.</p>
          <p>2. The LLM answers from it in one call, or calls more read-only tools (marked *) when needed.</p>
          <p>3. Cited ids are checked against tool results; anything not found is removed.</p>
          <p>4. Log text is treated as untrusted data (prompt-injection safe) and redacted before leaving your machine.</p>
          <p>5. Without an LLM key, the same tools produce a rule-based answer.</p>
          <p>Session: <span className="font-mono">{sessionId || "…"}</span></p>
        </CardContent>
      </Card>
    </div>
  );
}

export default function AdvisorPage() {
  return (
    <Suspense fallback={null}>
      <Day2Shell title="Advisor" subtitle="Ask operational questions in plain language; answers cite incidents, predictions, actions and log lines.">
        {({ runId, summary }) => <Chat key={runId} runId={runId} summary={summary} />}
      </Day2Shell>
    </Suspense>
  );
}
