"use client";

import React, { Suspense, useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { AnalysisHeaderBar, useSelectedAnalysisRun } from "@/components/analysis/AnalysisRunSelector";
import { EvidenceDetailPanel } from "@/components/analysis/EvidenceDetailPanel";
import { Badge, severityVariant } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorBanner, LoadingState, StatusIndicator } from "@/components/ui/primitives";
import type { AnomalyDetailResponse, AnomalyItem } from "@/types";

function EvidenceExplorerContent() {
  const { runs, selectedRun, error, reload, selectRun } = useSelectedAnalysisRun();
  const [anomalies, setAnomalies] = useState<AnomalyItem[]>([]);
  const [selectedAnomalyId, setSelectedAnomalyId] = useState("");
  const [detail, setDetail] = useState<AnomalyDetailResponse | null>(null);

  const loadList = useCallback(async () => {
    if (!selectedRun) return;
    try {
      const res = await api.listAnalysisAnomalies(selectedRun.id, { page_size: 200 });
      setAnomalies(res.items);
      setSelectedAnomalyId((prev) =>
        prev && res.items.some((a) => a.anomaly_id === prev)
          ? prev
          : res.items[0]?.anomaly_id || ""
      );
    } catch {
      setAnomalies([]);
    }
  }, [selectedRun]);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    api
      .listAnalysisAnomalies(selectedRun.id, { page_size: 200 })
      .then((res) => {
        if (!cancelled) {
          setAnomalies(res.items);
          setSelectedAnomalyId((prev) =>
            prev && res.items.some((a) => a.anomaly_id === prev)
              ? prev
              : res.items[0]?.anomaly_id || ""
          );
        }
      })
      .catch(() => {
        if (!cancelled) setAnomalies([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun]);

  useEffect(() => {
    if (!selectedRun || !selectedAnomalyId) return;
    let cancelled = false;
    api
      .getAnalysisAnomalyDetail(selectedRun.id, selectedAnomalyId)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .catch(() => {
        if (!cancelled) setDetail(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRun, selectedAnomalyId]);

  return (
    <div>
      <AnalysisHeaderBar
        title="Evidence Explorer"
        subtitle="Inspect verified raw log snippets, recalculated window metrics, and deterministic DuckDB verification records."
        runs={runs}
        selectedRun={selectedRun}
        onSelectRun={selectRun}
        onRefresh={() => {
          void reload();
          void loadList();
        }}
      />

      {error && <ErrorBanner message={error} />}

      {anomalies.length === 0 ? (
        <EmptyState
          title="No anomalies recorded"
          description="Select an analysis run with verified or unresolved anomaly findings."
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-12">
          <Card className="lg:col-span-4">
            <CardHeader>
              <CardTitle>Findings ({anomalies.length})</CardTitle>
            </CardHeader>
            <CardContent className="max-h-[720px] space-y-2 overflow-y-auto">
              {anomalies.map((a) => (
                <button
                  key={a.anomaly_id}
                  type="button"
                  onClick={() => setSelectedAnomalyId(a.anomaly_id)}
                  className={`w-full rounded-xl border p-3 text-left text-xs transition-colors cursor-pointer ${
                    selectedAnomalyId === a.anomaly_id
                      ? "border-[var(--accent-primary)] bg-[var(--bg-canvas)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:bg-[var(--bg-muted)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{a.anomaly_id}</span>
                    <div className="flex items-center gap-1.5">
                      <Badge variant={severityVariant(a.severity)}>{a.severity}</Badge>
                      <span className="text-[11px] font-medium tabular-nums text-[var(--text-secondary)]">
                        {a.anomaly_score.toFixed(1)}
                      </span>
                    </div>
                  </div>
                  <div className="mt-1 font-medium text-[var(--text-primary)]">{a.title}</div>
                  <div className="mt-1 flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                    <span>{a.affected_service}</span>
                    <StatusIndicator status={a.validation_status} />
                  </div>
                </button>
              ))}
            </CardContent>
          </Card>

          <div className="lg:col-span-8">
            {detail ? <EvidenceDetailPanel detail={detail} /> : <LoadingState rows={3} />}
          </div>
        </div>
      )}
    </div>
  );
}

export default function EvidenceExplorerPage() {
  return (
    <Suspense fallback={<LoadingState rows={3} />}>
      <EvidenceExplorerContent />
    </Suspense>
  );
}
