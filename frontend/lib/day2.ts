/** Day 2 API client + types (kept separate from the shared Day 1 client and types). */
import { API_BASE } from "@/lib/api";

export type Day1RunOption = {
  analysis_run_id: string;
  dataset: string | null;
  run_id: string | null;
  total_records: number | null;
  verified_anomalies: number;
  has_day2: boolean;
  modified_at: string;
};

export type EvidenceLog = { log_id: string; source_file?: string; line_number?: number; raw_log: string } | null;
export type TimelineItem = {
  time: string | null;
  anomaly_id: string;
  service: string;
  component?: string | null;
  title: string;
  anomaly_type?: string;
  severity: string;
  score?: number;
  validation_status?: string;
  evidence_log: EvidenceLog;
};
export type Relationship = { type: string; status: "observed" | "inferred"; score: number; explanation: string };
export type IncidentLink = {
  from: string;
  to: string;
  strength: "strong" | "medium" | "weak";
  relationships: Relationship[];
  gap_seconds: number;
  shared_ids: string[];
  shared_event_ids: string[];
  semantic_similarity: number | null;
  evidence_log_ids: string[];
};
export type GraphNode = { id: string; type: string; label: string; severity?: string; time?: string };
export type GraphEdge = { source: string; target: string; type: string; status: string; score: number; explanation?: string; time_diff_seconds?: number };
export type Incident = {
  incident_id: string;
  rank: number;
  title: string;
  start: string | null;
  end: string | null;
  duration_seconds: number;
  services: string[];
  components: string[];
  anomaly_ids: string[];
  anomaly_types: string[];
  severity: string;
  incident_score: number;
  correlation_confidence: string;
  verified_anomalies: number;
  root_cause_candidate: { anomaly_id: string; service: string; title: string; reason: string; event_templates?: string[] };
  propagation_sequence: { service: string; first_seen: string; anomaly_id: string }[];
  observed_relationships: string[];
  inferred_relationships: string[];
  alternative_explanations: string[];
  missing_context: string[];
  confidence_rationale: string;
  graph: { nodes: GraphNode[]; edges: GraphEdge[] };
  identifier_traces: { identifier: string; logs: { log_id: string; timestamp: string; service: string; level: string; raw_log: string }[] }[];
  links: IncidentLink[];
  timeline: TimelineItem[];
  context: { logs_in_span: number; error_or_worse: number; warnings: number; top_event_categories?: { category: string; count: number }[] };
  recurrence?: { seen_before: number; previous_incident_ids: string[]; first_seen: string | null };
  validation_status?: string;
};
export type Driver = { feature: string; label: string; observed: number; baseline: number; z_score: number };
export type ServiceRisk = {
  service: string;
  risk_level: "low" | "medium" | "high";
  risk_score: number;
  score_type: string;
  signals: Record<string, number | null>;
  drivers: Driver[];
  why: string;
  prediction_type: string | null;
  as_of: string;
  history_windows: number;
};
export type Prediction = {
  prediction_id: string;
  prediction_timestamp: string;
  affected_service: string;
  prediction_type: string;
  predicted_issue: string;
  forecast_horizon_minutes: number;
  risk_level: string;
  risk_score: number;
  score_type: string;
  forecast_metrics: { metric: string; model_used: string; threshold: number; current: number; first_breach_minutes: number | null }[];
  precursor_signals: Driver[];
  supporting_anomaly_ids: string[];
  supporting_log_ids: string[];
  model_used: string;
  confidence_rationale: string;
  limitations: string[];
  validation_status: string;
};
export type Forecast = {
  service: string;
  metric: string;
  metric_label: string;
  model_used: string;
  backtest: Record<string, { mae: number; rmse: number; n_backtest: number }>;
  threshold: number;
  baseline_mean: number;
  current: number;
  horizons: { horizon_minutes: number; forecast: number; lower: number; upper: number; status: string }[];
  first_breach_minutes: number | null;
  inputs_end: string;
  observed: { time: string; value: number }[];
  forecast: { time: string; value: number; lower: number; upper: number }[];
};
export type Action = {
  recommendation_id: string;
  plan_id: string;
  incident_id: string | null;
  prediction_id: string | null;
  priority: string;
  action_type: "diagnostic" | "mitigation";
  action: string;
  justification: string;
  expected_impact: string;
  preconditions: string[];
  verification_steps: string[];
  possible_risks: string[];
  requires_human_approval: boolean;
  supporting_log_ids: string[];
  supporting_anomaly_ids: string[];
  supporting_prediction_ids: string[];
  knowledge_source: string;
  confidence_rationale: string;
  limitations: string[];
  expected_recovery_time: string;
  validation_status?: string;
};
export type Plan = {
  plan_id: string;
  rank: number;
  kind: string;
  incident_id: string | null;
  prediction_ids: string[];
  target_services: string[];
  priority: string;
  summary: string;
  failure_categories: string[];
  action_ids: string[];
  history: { seen_before: number; previous_incident_ids: string[]; observed_recovery: string | null } | null;
  missing_information: string[];
  explanation_llm?: string;
};
export type ValidationResult = {
  finding_id: string;
  finding_type: string;
  status: string;
  verified_claims: string[];
  validation_errors: string[];
  target_agent: string | null;
  reinvestigation_task: string | null;
  critic_notes?: string[];
};
export type TraceStep = { agent: string; task: string; parent_task?: string | null; parallel_group?: string | null; tools: string[]; duration_ms: number; summary: string; finished_at: string };
export type Day2Summary = {
  analysis_run_id: string;
  dataset: string;
  day1_run_label: string;
  as_of: string | null;
  generated_at: string;
  executive_summary: string;
  executive_summary_mode: string;
  plan: { run_correlation: boolean; run_prediction: boolean; reasons: string[] } | null;
  headline: {
    day1_anomalies: number;
    day1_verified_anomalies: number;
    incidents: number;
    multi_service_incidents: number;
    predictions: number;
    ongoing_incidents: number;
    forecast_breaches: number;
    high_risk_services: number;
    medium_risk_services: number;
    action_plans: number;
    actions: number;
    verified_findings: number;
    unverified_findings: number;
    prediction_cutoff: string | null;
  };
  correlation: { status: string; incidents: Incident[]; config?: Record<string, unknown>; link_strength_totals?: Record<string, number>; limitations?: string[] };
  prediction: {
    status: string;
    prediction_cutoff: string;
    window_seconds: number;
    horizons_minutes: number[];
    method: string;
    predictions: Prediction[];
    service_risk: ServiceRisk[];
    forecasts: Forecast[];
    forecast_model_selection: Record<string, number>;
    supervised: Record<string, unknown> & { status: string; reason?: string; note?: string };
    abstentions: { scope: string; reason: string }[];
    limitations: string[];
  };
  recommendation: { status: string; plans: Plan[]; recommendations: Action[]; llm_explanations_used: boolean; knowledge_base?: { entries: number } };
  validation: { results: ValidationResult[]; status_counts: Record<string, number>; reinvestigation_requests: { target_agent: string; finding_id: string; task: string }[]; critic: Record<string, unknown> };
  agent_trace: TraceStep[];
  retries: Record<string, number>;
  limitations: string[];
  replay?: { as_of: string; future_predictions: number; hits: number; outcomes: { prediction_id: string; service: string; type: string; followed_by_anomaly_within_horizon: boolean; lead_time_seconds: number | null }[] };
};

export async function day2Fetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}/api/v1/day2${path}`, {
    ...init,
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  if (!res.ok) {
    let detail = `API error (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const fmtTime = (t: string | null | undefined) => (t ? t.replace("T", " ").slice(0, 19) : "—");
export const riskVariant = (level: string) => (level === "high" ? "critical" : level === "medium" ? "warning" : "accent");
export const confVariant = (c: string) => (c === "high" ? "success" : c === "medium" ? "warning" : "muted");
export const statusBadge = (s?: string) =>
  s === "verified" ? "success" : s === "requires_reinvestigation" ? "warning" : s ? "error" : "muted";
export const PRED_TYPE_LABEL: Record<string, string> = {
  ongoing_incident: "Ongoing (current state)",
  forecast_threshold_breach: "Forecast threshold breach",
  predicted_incident: "Predicted incident (ML)",
  emerging_risk: "Emerging risk",
};

export const fmtNum = (v: number | null | undefined) => {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const a = Math.abs(v);
  if (a >= 1e6) return v.toExponential(2);
  if (a >= 100) return v.toFixed(0);
  if (a >= 1) return v.toFixed(2);
  return v.toPrecision(2);
};
