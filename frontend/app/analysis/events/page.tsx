"use client";

import React, { Suspense, useCallback, useEffect, useState } from "react";
import { Cpu, Layers, Search } from "lucide-react";
import { api } from "@/lib/api";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { Badge, severityVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  DataTable,
  EmptyState,
  ErrorBanner,
  FilterBar,
  LoadingState,
  MetricCard,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";
import type { EventTemplateItem } from "@/types";

function EventIntelligenceContent() {
  const { runs, selectedRun, error, reload, selectRun } = useSelectedAnalysisRun();
  const [templates, setTemplates] = useState<EventTemplateItem[]>([]);
  const [totalTemplates, setTotalTemplates] = useState(0);
  const [clsMeta, setClsMeta] = useState<{
    model_version?: string;
    cache_hits?: number;
    llm_calls?: number;
  }>({});
  const [searchQuery, setSearchQuery] = useState("");
  const [novelOnly, setNovelOnly] = useState(false);
  const [loading, setLoading] = useState(false);

  const loadTemplates = useCallback(async () => {
    if (!selectedRun) return;
    setLoading(true);
    try {
      const res = await api.getAnalysisTemplates(selectedRun.id, {
        search: searchQuery.trim() || undefined,
        novel_only: novelOnly,
      });
      setTemplates(res.items);
      setTotalTemplates(res.total_templates);
      setClsMeta(res.classification_metadata || {});
    } catch {
      setTemplates([]);
    } finally {
      setLoading(false);
    }
  }, [selectedRun, searchQuery, novelOnly]);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    api
      .getAnalysisTemplates(selectedRun.id, {
        search: searchQuery.trim() || undefined,
        novel_only: novelOnly,
      })
      .then((res) => {
        if (!cancelled) {
          setTemplates(res.items);
          setTotalTemplates(res.total_templates);
          setClsMeta(res.classification_metadata || {});
        }
      })
      .catch(() => {
        if (!cancelled) setTemplates([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun, searchQuery, novelOnly]);

  return (
    <div>
      <AnalysisHeaderBar
        title="Event Intelligence"
        subtitle="Drain3 mined templates, SQL-cached semantic classifications, novelty scores, and cosine similarity search."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          void loadTemplates();
        }}
      />

      {error && <ErrorBanner message={error} />}

      <div className="mb-6 grid gap-4 sm:grid-cols-3">
        <MetricCard
          tone="blue"
          label="Templates Mined"
          value={totalTemplates}
          subtext={`${templates.filter((t) => t.is_novel).length} flagged novel`}
          icon={Layers}
        />
        <MetricCard
          tone="lavender"
          label="Classification Cache"
          value={`${clsMeta.cache_hits ?? 0} hits`}
          subtext={`${clsMeta.llm_calls ?? 0} LLM batch call(s)`}
          icon={Cpu}
        />
        <MetricCard
          tone="neutral"
          label="Classification Model"
          value={clsMeta.model_version || "deterministic_fallback"}
          subtext="Deterministic fallback labeled low-confidence"
        />
      </div>

      <FilterBar className="mb-6">
        <div className="relative flex-1 min-w-[240px]">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
          <Input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search semantically (e.g. 'timeout', 'HTTP 503', 'connection refused')..."
            className="pl-8"
          />
        </div>
        <label className="flex items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-xs text-[var(--text-secondary)] cursor-pointer">
          <input
            type="checkbox"
            checked={novelOnly}
            onChange={(e) => setNovelOnly(e.target.checked)}
            className="h-3.5 w-3.5 rounded accent-[var(--accent-primary)]"
          />
          Novel Templates Only
        </label>
        <Button variant="secondary" size="sm" onClick={() => void loadTemplates()}>
          Search Embeddings
        </Button>
      </FilterBar>

      <Card>
        <CardHeader>
          <CardTitle>Extracted Event Templates ({templates.length})</CardTitle>
          <CardDescription>
            Normalized patterns clustered chronologically by Drain3 (sim_th=0.70, depth=4)
          </CardDescription>
        </CardHeader>
        <CardContent>
          {loading ? (
            <LoadingState rows={3} />
          ) : templates.length === 0 ? (
            <EmptyState
              title="No event templates matched"
              description="Clear search filters or select a completed analysis run."
            />
          ) : (
            <DataTable>
              <TableHeader>
                <TableRow>
                  <TableHead>ID</TableHead>
                  <TableHead>Service</TableHead>
                  <TableHead>Template & Domain Meaning</TableHead>
                  <TableHead>Flags</TableHead>
                  <TableHead>Source</TableHead>
                  <TableHead className="text-right">Count</TableHead>
                  <TableHead className="text-right">Novelty</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {templates.map((t) => {
                  const cls = t.classification;
                  return (
                    <TableRow key={t.event_id}>
                      <TableCell className="font-mono font-semibold whitespace-nowrap">
                        {t.event_id}
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-[var(--text-secondary)]">
                        {t.service}
                      </TableCell>
                      <TableCell className="max-w-xl space-y-1">
                        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-1.5 font-mono text-[11px] break-all">
                          {t.template_text}
                        </div>
                        {cls && (
                          <div className="text-[11px] text-[var(--text-secondary)]">
                            <strong className="text-[var(--text-primary)]">{cls.event_name}</strong>{" "}
                            — {cls.domain_meaning}
                          </div>
                        )}
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          {t.is_novel && <Badge variant="warning">Novel</Badge>}
                          {t.is_rare && <Badge variant="error">Rare</Badge>}
                          {cls && (
                            <Badge variant={severityVariant(cls.severity_hint)}>
                              {cls.event_type}
                            </Badge>
                          )}
                          {t.similarity_score !== null && (
                            <Badge variant="accent">cos {t.similarity_score.toFixed(2)}</Badge>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="text-[11px] text-[var(--text-secondary)] whitespace-nowrap">
                        {cls ? `${cls.classification_source} (${cls.classification_confidence})` : "—"}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {t.count}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {t.semantic_novelty_score.toFixed(2)}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </DataTable>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

export default function EventIntelligencePage() {
  return (
    <Suspense fallback={<LoadingState rows={3} />}>
      <EventIntelligenceContent />
    </Suspense>
  );
}
