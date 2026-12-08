"use client";

import React from "react";
import { useParams } from "next/navigation";
import { ExtractionResultsView } from "@/components/results/ExtractionResultsView";

export default function JobResultsPage() {
  const params = useParams<{ jobId: string }>();
  return <ExtractionResultsView jobId={params.jobId} />;
}
