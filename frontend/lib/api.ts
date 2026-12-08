import type {
  AdvisorMessageItem,
  AdvisorSessionItem,
  AgentDecisionTrace,
  AgentsGraphPayload,
  AnalysisRun,
  AnomalyDetailResponse,
  AnomalyItem,
  BaselineItem,
  CorrelatedIncidentItem,
  Day1SummaryPayload,
  EventTemplateItem,
  ExplorationReport,
  FeatureWindowRow,
  MetricFeatureDefinition,
  OverviewStats,
  ParserDetail,
  ParserVersion,
  PredictionsPayload,
  ProcessingJob,
  RecommendationRecordItem,
  SandboxValidationResult,
  SchemaField,
  StructuredLogRow,
  UploadItem,
} from "@/types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "http://localhost:8000";

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    cache: "no-store",
  });
  if (!res.ok) {
    let detail = `API error (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // ignore parse failure
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getHealth: () =>
    apiFetch<{ status: string; service: string; llm_provider: string; llm_model: string }>(
      "/health"
    ),

  getOverview: () => apiFetch<OverviewStats>("/api/v1/overview"),

  listUploads: (page = 1, pageSize = 20) =>
    apiFetch<{ items: UploadItem[]; total: number; page: number; page_size: number }>(
      `/api/v1/uploads?page=${page}&page_size=${pageSize}`
    ),

  uploadFileWithProgress: (
    file: File,
    options: { autoProcess?: boolean; runId?: string; parserVersionId?: string },
    onProgress?: (pct: number) => void
  ): Promise<UploadItem> => {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${API_BASE}/api/v1/uploads`);
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && onProgress) {
          onProgress(Math.round((ev.loaded / ev.total) * 100));
        }
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(JSON.parse(xhr.responseText) as UploadItem);
        } else {
          try {
            const err = JSON.parse(xhr.responseText);
            reject(new Error(err.detail || `Upload failed (${xhr.status})`));
          } catch {
            reject(new Error(`Upload failed (${xhr.status})`));
          }
        }
      };
      xhr.onerror = () => reject(new Error("Network error while uploading file to backend"));
      const form = new FormData();
      form.append("file", file);
      form.append("auto_process", String(Boolean(options.autoProcess)));
      if (options.runId) form.append("run_id", options.runId);
      if (options.parserVersionId) form.append("parser_version_id", options.parserVersionId);
      xhr.send(form);
    });
  },

  triggerProcess: (
    fileId: string,
    body?: { run_id?: string; parser_version_id?: string; force_rediscover?: boolean }
  ) =>
    apiFetch<ProcessingJob>(`/api/v1/uploads/${fileId}/process`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    }),

  listJobs: (page = 1, pageSize = 25, status?: string) => {
    const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
    if (status) params.set("status", status);
    return apiFetch<{ items: ProcessingJob[]; total: number; page: number; page_size: number }>(
      `/api/v1/jobs?${params.toString()}`
    );
  },

  getJob: (jobId: string) => apiFetch<ProcessingJob>(`/api/v1/jobs/${jobId}`),

  getJobResults: (jobId: string) =>
    apiFetch<{
      job: ProcessingJob;
      profile: Record<string, unknown>;
      newly_discovered_fields: Array<{
        field_name: string;
        data_type: string;
        unit: string | null;
        category: string;
        description: string;
        extraction_rule: string | null;
      }>;
      dynamic_attribute_keys: string[];
      preview_rows: StructuredLogRow[];
    }>(`/api/v1/jobs/${jobId}/results`),

  getJobRejections: (jobId: string, page = 1, pageSize = 50) =>
    apiFetch<{
      items: Array<{ line_number: number; reason: string; raw_log: string }>;
      total: number;
      page: number;
      page_size: number;
    }>(`/api/v1/jobs/${jobId}/rejections?page=${page}&page_size=${pageSize}`),

  listParsers: () => apiFetch<ParserVersion[]>("/api/v1/parsers"),

  getParserDetail: (parserId: string) => apiFetch<ParserDetail>(`/api/v1/parsers/${parserId}`),

  validateParserSandbox: (
    parserId: string,
    sampleLines: string[],
    versionId?: string
  ) =>
    apiFetch<SandboxValidationResult>(`/api/v1/parsers/${parserId}/validate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sample_lines: sampleLines, version_id: versionId }),
    }),

  activateParser: (parserId: string) =>
    apiFetch<ParserVersion>(`/api/v1/parsers/${parserId}/activate`, { method: "POST" }),

  listSchemaFields: () => apiFetch<SchemaField[]>("/api/v1/schema/fields"),

  listDynamicFields: () => apiFetch<SchemaField[]>("/api/v1/schema/dynamic-fields"),

  getExploration: (jobId: string) =>
    apiFetch<ExplorationReport>(`/api/v1/results/${jobId}/exploration`),

  getResultLogs: (
    jobId: string,
    params: {
      page?: number;
      page_size?: number;
      service?: string;
      component?: string;
      level?: string;
      event_category?: string;
      status_code?: string;
      search?: string;
      from_time?: string;
      to_time?: string;
      sort_desc?: boolean;
    }
  ) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") {
        qs.set(k, String(v));
      }
    });
    return apiFetch<{
      items: StructuredLogRow[];
      total: number;
      page: number;
      page_size: number;
    }>(`/api/v1/results/${jobId}/logs?${qs.toString()}`);
  },

  getResultMetrics: (
    jobId: string,
    params: {
      service?: string;
      component?: string;
      level?: string;
      from_time?: string;
      to_time?: string;
      metric_name?: string;
    }
  ) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") {
        qs.set(k, String(v));
      }
    });
    return apiFetch<{
      job_id: string;
      summary: ExplorationReport["groups"][0];
      selected_metric: string;
      histogram: Array<{ bucket: string; count: number }>;
    }>(`/api/v1/results/${jobId}/metrics?${qs.toString()}`);
  },

  getJobEventsUrl: (jobId: string) => `${API_BASE}/api/v1/jobs/${jobId}/events`,
  getDownloadCsvUrl: (jobId: string, mode: "canonical" | "extended" = "canonical") =>
    `${API_BASE}/api/v1/jobs/${jobId}/download?mode=${mode}`,
  getDownloadRejectionsUrl: (jobId: string) =>
    `${API_BASE}/api/v1/jobs/${jobId}/rejections?download=true`,
  getDownloadExplorationMdUrl: (jobId: string) =>
    `${API_BASE}/api/v1/results/${jobId}/exploration?format=md`,

  // ---------- Day 1 Multi-Agent Analysis Endpoints ----------

  startAnalysisRun: (body: {
    processing_job_id?: string;
    uploaded_file_id?: string;
    run_id?: string;
    baseline_run_id?: string;
    window_seconds?: number[];
    use_llm_classification?: boolean;
    enable_isolation_forest?: boolean;
    enable_sequence_analysis?: boolean;
    max_reinvestigations?: number;
  }) =>
    apiFetch<AnalysisRun>("/api/v1/analysis/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  listAnalysisRuns: (limit = 30) =>
    apiFetch<AnalysisRun[]>(`/api/v1/analysis/runs?limit=${limit}`),

  getAnalysisRun: (runId: string) =>
    apiFetch<AnalysisRun>(`/api/v1/analysis/runs/${runId}`),

  cancelAnalysisRun: (runId: string) =>
    apiFetch<AnalysisRun>(`/api/v1/analysis/runs/${runId}/cancel`, { method: "POST" }),

  getAnalysisEventsUrl: (runId: string) =>
    `${API_BASE}/api/v1/analysis/runs/${runId}/events`,

  getAnalysisTrace: (runId: string) =>
    apiFetch<{
      analysis_run_id: string;
      status: string;
      traces: AgentDecisionTrace[];
      validation_results: Array<{
        anomaly_id: string;
        validation_status: string;
        verified_claims: string[];
        unsupported_claims: string[];
        requested_reinvestigation: Record<string, unknown> | null;
        attempt_number: number;
      }>;
    }>(`/api/v1/analysis/runs/${runId}/trace`),

  getAnalysisAgents: (runId: string) =>
    apiFetch<AgentsGraphPayload>(`/api/v1/analysis/runs/${runId}/agents`),

  listAnalysisAnomalies: (
    runId: string,
    params?: {
      service?: string;
      component?: string;
      severity?: string;
      detector?: string;
      validation_status?: string;
      anomaly_type?: string;
      page?: number;
      page_size?: number;
    }
  ) => {
    const qs = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") {
        qs.set(k, String(v));
      }
    });
    return apiFetch<{
      analysis_run_id: string;
      total: number;
      page: number;
      page_size: number;
      items: AnomalyItem[];
    }>(`/api/v1/analysis/runs/${runId}/anomalies?${qs.toString()}`);
  },

  getAnalysisAnomalyDetail: (runId: string, anomalyId: string) =>
    apiFetch<AnomalyDetailResponse>(`/api/v1/analysis/runs/${runId}/anomalies/${anomalyId}`),

  getAnalysisTemplates: (
    runId: string,
    params?: { search?: string; novel_only?: boolean }
  ) => {
    const qs = new URLSearchParams();
    if (params?.search) qs.set("search", params.search);
    if (params?.novel_only) qs.set("novel_only", "true");
    return apiFetch<{
      analysis_run_id: string;
      classification_metadata: {
        model_version?: string;
        cache_hits?: number;
        llm_calls?: number;
      };
      total_templates: number;
      similar_search_hits: Array<{ event_id: string; cosine_similarity: number }>;
      items: EventTemplateItem[];
    }>(`/api/v1/analysis/runs/${runId}/templates?${qs.toString()}`);
  },

  getAnalysisMetrics: (runId: string) =>
    apiFetch<{
      analysis_run_id: string;
      detector_results: Record<string, unknown>;
      detector_runs: Array<{
        detector_type: string;
        service: string;
        window_seconds: number;
        windows_evaluated: number;
        anomalies_flagged: number;
        summary: Record<string, unknown>;
      }>;
      trained_models: Array<{
        service: string;
        detector_type: string;
        feature_names: string[];
        training_window_count: number;
        random_seed: number;
        threshold: number;
        training_period: string | null;
      }>;
    }>(`/api/v1/analysis/runs/${runId}/metrics`),

  getAnalysisBaselines: (runId: string) =>
    apiFetch<{
      analysis_run_id: string;
      items: BaselineItem[];
    }>(`/api/v1/analysis/runs/${runId}/baselines`),

  getAnalysisFeatures: (
    runId: string,
    params?: { window_seconds?: number; service?: string; limit?: number }
  ) => {
    const qs = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") {
        qs.set(k, String(v));
      }
    });
    return apiFetch<{
      analysis_run_id: string;
      feature_definitions: MetricFeatureDefinition[];
      window_rows: FeatureWindowRow[];
    }>(`/api/v1/analysis/runs/${runId}/features?${qs.toString()}`);
  },

  getAnalysisSummary: (runId: string) =>
    apiFetch<Day1SummaryPayload>(`/api/v1/analysis/runs/${runId}/summary`),

  getAnalysisDownloadUrl: (
    runId: string,
    artifact:
      | "summary_md"
      | "summary_json"
      | "final_report_md"
      | "final_report_json"
      | "correlation_graph"
      | "predictions"
      | "recommendations"
      | "anomalies"
      | "evidence"
      | "agent_trace"
      | "templates"
      | "classifications"
      | "baselines"
      | "detector_results"
      | "enriched_parquet"
      | "features_parquet"
  ) => `${API_BASE}/api/v1/analysis/runs/${runId}/download?artifact=${artifact}`,

  startInvestigation: (body: {
    processing_job_id?: string;
    uploaded_file_id?: string;
    source_analysis_run_id?: string;
    run_id?: string;
    baseline_run_id?: string;
    investigation_mode?: "day1" | "day2" | "replay";
    enable_day2?: boolean;
    cutoff_timestamp?: string;
    forecast_horizons_minutes?: number[];
    window_seconds?: number[];
    use_llm_classification?: boolean;
    enable_isolation_forest?: boolean;
    enable_sequence_analysis?: boolean;
    max_reinvestigations?: number;
  }) =>
    apiFetch<AnalysisRun>("/api/v1/investigations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  listInvestigationIncidents: (runId: string, params?: { service?: string; severity?: string }) => {
    const qs = new URLSearchParams();
    if (params?.service) qs.set("service", params.service);
    if (params?.severity) qs.set("severity", params.severity);
    return apiFetch<{ analysis_run_id: string; total: number; items: CorrelatedIncidentItem[] }>(
      `/api/v1/investigations/${runId}/incidents?${qs.toString()}`
    );
  },

  listInvestigationPredictions: (runId: string, params?: { service?: string; risk_level?: string }) => {
    const qs = new URLSearchParams();
    if (params?.service) qs.set("service", params.service);
    if (params?.risk_level) qs.set("risk_level", params.risk_level);
    return apiFetch<PredictionsPayload>(
      `/api/v1/investigations/${runId}/predictions?${qs.toString()}`
    );
  },

  listInvestigationRecommendations: (runId: string, params?: { priority?: string; action_type?: string }) => {
    const qs = new URLSearchParams();
    if (params?.priority) qs.set("priority", params.priority);
    if (params?.action_type) qs.set("action_type", params.action_type);
    return apiFetch<{ analysis_run_id: string; total: number; items: RecommendationRecordItem[] }>(
      `/api/v1/investigations/${runId}/recommendations?${qs.toString()}`
    );
  },

  getInvestigationSummary: (runId: string) =>
    apiFetch<Record<string, unknown>>(`/api/v1/investigations/${runId}/summary`),

  getInvestigationTrace: (runId: string) =>
    apiFetch<{
      analysis_run_id: string;
      status: string;
      traces: AgentDecisionTrace[];
      validation_results: Array<Record<string, unknown>>;
      day2_validation_results: Array<{
        finding_id: string;
        finding_type: string;
        status: string;
        verified_claims: string[];
        unsupported_claims: string[];
        validation_errors: string[];
        target_agent: string | null;
        reinvestigation_task: string | null;
        attempt_number: number;
      }>;
    }>(`/api/v1/investigations/${runId}/trace`),

  createAdvisorSession: (body: { analysis_run_id: string; title?: string }) =>
    apiFetch<AdvisorSessionItem>("/api/v1/advisor/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  listAdvisorSessions: (analysisRunId?: string) => {
    const qs = analysisRunId ? `?analysis_run_id=${encodeURIComponent(analysisRunId)}` : "";
    return apiFetch<AdvisorSessionItem[]>(`/api/v1/advisor/sessions${qs}`);
  },

  getAdvisorSessionMessages: (sessionId: string) =>
    apiFetch<AdvisorSessionItem>(`/api/v1/advisor/sessions/${sessionId}/messages`),

  sendAdvisorMessage: (sessionId: string, question: string) =>
    apiFetch<AdvisorMessageItem>(`/api/v1/advisor/sessions/${sessionId}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    }),
};
