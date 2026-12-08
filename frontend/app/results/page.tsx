"use client";

import React, { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { FileSearch, UploadCloud } from "lucide-react";
import { api } from "@/lib/api";
import type { ProcessingJob } from "@/types";
import { ExtractionResultsView } from "@/components/results/ExtractionResultsView";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { EmptyState, FilterBar, LoadingState } from "@/components/ui/primitives";

function ResultsIndexInner() {
  const searchParams = useSearchParams();
  const initialQuery = searchParams.get("q") || "";
  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string>("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api
      .listJobs(1, 50)
      .then((res) => {
        const usable = res.items
          .filter((j) => Boolean(j.output_csv_path))
          .sort((a, b) => (b.parsed_records || 0) - (a.parsed_records || 0));
        setJobs(usable);
        if (usable.length > 0) setSelectedJobId(usable[0].id);
      })
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <LoadingState rows={3} />;

  if (jobs.length === 0) {
    return (
      <EmptyState
        icon={FileSearch}
        title="No Extraction Results Yet"
        description="Upload and extract a log file first to explore structured records and export CSVs."
        action={
          <Link href="/upload">
            <Button size="sm">
              <UploadCloud className="h-3.5 w-3.5" />
              Upload Logs
            </Button>
          </Link>
        }
      />
    );
  }

  return (
    <div className="space-y-5">
      <FilterBar className="justify-between">
        <span className="text-xs font-medium text-[var(--text-secondary)]">
          Active Extraction Dataset
        </span>
        <Select
          value={selectedJobId}
          onChange={(e) => setSelectedJobId(e.target.value)}
          className="min-w-72"
        >
          {jobs.map((j) => (
            <option key={j.id} value={j.id}>
              {j.original_filename} · {j.format_name || "unknown"} (
              {j.parsed_records.toLocaleString()} records)
            </option>
          ))}
        </Select>
      </FilterBar>
      {selectedJobId && (
        <ExtractionResultsView
          key={selectedJobId}
          jobId={selectedJobId}
          initialSearch={initialQuery}
        />
      )}
    </div>
  );
}

export default function ResultsIndexPage() {
  return (
    <Suspense fallback={<LoadingState rows={3} />}>
      <ResultsIndexInner />
    </Suspense>
  );
}
