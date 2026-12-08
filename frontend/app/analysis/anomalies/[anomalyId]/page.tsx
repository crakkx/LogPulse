"use client";

import React, { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { api } from "@/lib/api";
import { EvidenceDetailPanel } from "@/components/analysis/EvidenceDetailPanel";
import { Button } from "@/components/ui/button";
import { ErrorBanner, LoadingState } from "@/components/ui/primitives";
import type { AnomalyDetailResponse } from "@/types";

function AnomalyDetailRouteContent() {
  const params = useParams<{ anomalyId: string }>();
  const searchParams = useSearchParams();
  const runId = searchParams.get("runId") || "";
  const anomalyId = decodeURIComponent(params.anomalyId || "");

  const [detail, setDetail] = useState<AnomalyDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        let targetRun = runId;
        if (!targetRun) {
          const list = await api.listAnalysisRuns(1);
          targetRun = list[0]?.id || "";
        }
        if (!targetRun) {
          if (!cancelled) setError("No analysis run ID specified.");
          return;
        }
        const res = await api.getAnalysisAnomalyDetail(targetRun, anomalyId);
        if (!cancelled) {
          setDetail(res);
          setError(null);
        }
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load anomaly evidence");
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [runId, anomalyId]);

  return (
    <div className="space-y-4">
      <div>
        <Link href={`/analysis/anomalies${runId ? `?runId=${encodeURIComponent(runId)}` : ""}`}>
          <Button variant="secondary" size="sm">
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Anomalies
          </Button>
        </Link>
      </div>

      {error ? (
        <ErrorBanner message={error} />
      ) : detail ? (
        <EvidenceDetailPanel detail={detail} />
      ) : (
        <LoadingState rows={3} />
      )}
    </div>
  );
}

export default function AnomalyDetailPage() {
  return (
    <Suspense fallback={<LoadingState rows={3} />}>
      <AnomalyDetailRouteContent />
    </Suspense>
  );
}
