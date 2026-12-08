export interface JobParserSummary {
  parser_version_id: string;
  format_name: string;
  version: number;
  generation_source: string;
  role: string;
  matched_records: number;
}

export interface ProcessingJob {
  id: string;
  uploaded_file_id: string;
  original_filename: string | null;
  file_size: number | null;
  parser_version_id: string | null;
  format_name: string | null;
  parser_version: number | null;
  generation_source: string | null;
  run_id: string;
  status: string;
  current_stage: string;
  progress: number;
  total_records: number;
  parsed_records: number;
  rejected_records: number;
  parsing_success_rate: number | null;
  llm_invocation_count: number;
  parser_reused: boolean;
  format_drift_detected: boolean;
  output_csv_path: string | null;
  rejection_file_path: string | null;
  exploration_report_path: string | null;
  exploration_md_path: string | null;
  profile_json_path: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  duration_seconds: number | null;
  parsers_used: JobParserSummary[];
}

export interface UploadItem {
  id: string;
  original_filename: string;
  stored_path: string;
  file_size: number;
  file_hash: string;
  detected_format: string | null;
  uploaded_at: string;
  duplicate_of_file_id?: string | null;
  job_id?: string | null;
}

export interface OverviewStats {
  total_uploaded_files: number;
  total_processed_logs: number;
  active_parser_configurations: number;
  llm_generated_parsers: number;
  recognized_log_formats: number;
  average_parsing_coverage: number;
  total_dynamic_fields: number;
  recent_jobs: ProcessingJob[];
  parser_reuse_stats: Array<{
    parser_version_id: string;
    format_name: string;
    version: number;
    generation_source: string;
    reuse_count: number;
    validation_score: number;
  }>;
}

export interface SchemaField {
  id: string;
  field_name: string;
  data_type: string;
  description: string;
  unit: string | null;
  field_category: string;
  is_canonical: boolean;
  nullable: boolean;
  created_at: string;
  associated_formats: string[];
  extraction_rules: Array<{
    format_name: string;
    parser_version: number | null;
    source_field: string | null;
    extraction_rule: string | null;
    example_values: unknown[];
    reason: string | null;
  }>;
}

export interface ParserVersion {
  id: string;
  log_format_id: string;
  format_name: string;
  format_description: string;
  version: number;
  parser_type: string;
  parser_configuration: Record<string, unknown>;
  field_mappings: Record<string, string>;
  pattern_fingerprint: string;
  validation_score: number;
  validation_report: {
    tested_sample_count?: number;
    passed_sample_count?: number;
    validation_score?: number;
    accepted?: boolean;
    threshold?: number;
    required_field_coverage?: Record<string, number>;
    dynamic_field_coverage?: Record<string, { matched_count: number; coverage_rate: number; examples: unknown[] }>;
    failed_examples?: Array<{ line_number: number; raw_log: string; reason: string }>;
    errors?: string[];
    warnings?: string[];
  };
  generation_source: string;
  llm_provider: string | null;
  llm_model: string | null;
  status: string;
  reuse_count: number;
  created_at: string;
  supported_fields: string[];
  dynamic_fields: Array<{
    field_name: string;
    data_type: string;
    unit: string | null;
    category: string;
    description: string;
    extraction_rule: string | null;
    example_values: unknown[];
    reason: string | null;
  }>;
}

export interface ParserDetail {
  format_id: string;
  format_name: string;
  description: string;
  format_signature: string;
  source_type: string;
  active: boolean;
  created_at: string;
  updated_at: string;
  active_version: ParserVersion | null;
  versions: ParserVersion[];
  discovery_runs: Array<{
    id: string;
    llm_provider: string;
    llm_model: string;
    attempt_number: number;
    duration_ms: number;
    prompt_tokens: number | null;
    completion_tokens: number | null;
    total_tokens: number | null;
    validation_status: string;
    validation_score: number | null;
    error_summary: string | null;
    created_at: string;
  }>;
}

export interface SandboxValidationResult {
  parser_version_id: string;
  format_name: string;
  version: number;
  validation_report: ParserVersion["validation_report"];
  extracted_preview: Array<{
    line_number: number;
    matched: boolean;
    record?: Record<string, unknown>;
    error?: string;
    raw_log?: string;
  }>;
}

export interface StructuredLogRow {
  log_id: string;
  dataset: string;
  run_id: string;
  source_file: string;
  line_number: string | number;
  origin_log: string;
  timestamp: string;
  timestamp_utc: string;
  epoch_seconds: string;
  service: string;
  component: string;
  level: string;
  level_raw: string;
  host: string;
  execution_id: string;
  request_id: string;
  resource_ids: string;
  message: string;
  http_method: string;
  http_path: string;
  status_code: string;
  latency_ms: string;
  response_bytes: string;
  operation_duration_ms: string;
  attributes: string;
  ground_truth: string;
  label_code: string;
  raw_log: string;
  _event?: string;
  attributes_parsed?: Record<string, unknown>;
  resource_ids_parsed?: string[];
}

export interface MetricStats {
  description: string;
  is_dynamic?: boolean;
  count: number;
  mean: number;
  min: number;
  max: number;
  p50: number;
  p95: number;
  p99: number;
  percentiles_approximate: boolean;
}

export interface ExplorationGroup {
  dataset: string;
  run_id: string;
  raw_format: string;
  total_logs: number;
  total_raw_records?: number;
  rejected_records?: number;
  parsing_coverage_pct?: number;
  first_timestamp: string | null;
  last_timestamp: string | null;
  duration_seconds: number | null;
  field_coverage: Record<string, { present: number; missing_or_empty: number; coverage_pct: number }>;
  dynamic_field_coverage: Record<string, { present: number; missing_or_empty: number; coverage_pct: number }>;
  severity_counts: Record<string, number>;
  original_severity_counts: Record<string, number>;
  overall_error_or_critical_log_pct: number;
  overall_warning_log_pct: number;
  services: Record<
    string,
    {
      logs: number;
      severity_counts: Record<string, number>;
      error_or_critical_log_pct: number;
      warning_log_pct: number;
      http_requests: number;
      http_4xx_pct: number | null;
      http_5xx_pct: number | null;
      event_counts: Record<string, number>;
      metrics: Record<string, MetricStats>;
    }
  >;
  components: Array<{
    service: string;
    component: string;
    logs: number;
    error_or_critical_log_pct: number;
    warning_log_pct: number;
  }>;
  event_counts: Record<string, number>;
  event_classification_mode: string;
  event_evidence: Record<
    string,
    {
      log_id: string;
      source_file: string;
      line_number: string | number;
      timestamp: string;
      service: string;
      component: string;
      level: string;
      raw_log: string;
    }
  >;
  top_patterns: Array<{
    service: string;
    component: string;
    pattern: string;
    count: number;
    evidence: {
      log_id: string;
      source_file: string;
      line_number: string | number;
      timestamp: string;
      service: string;
      component: string;
      level: string;
      raw_log: string;
    };
  }>;
  tracked_distinct_patterns: number;
  untracked_pattern_rows: number;
  timeline: Array<{
    window_start: string;
    logs: number;
    errors: number;
    warnings: number;
  }>;
  http_status_counts: Record<string, number>;
  metrics: Record<string, MetricStats>;
  top_hosts: Record<string, number>;
  distinct_known_hosts: number;
  ground_truth_counts: Record<string, number>;
  quality: Record<string, number>;
  sample_raw_log: {
    raw_log: string;
    source_file: string;
    line_number: string | number;
  } | null;
}

export interface ExplorationReport {
  input_csv: string;
  groups: ExplorationGroup[];
  original_parser_profile?: Record<string, unknown>;
}

// ---------- Day 1 Multi-Agent Intelligence Types ----------

export interface AnalysisRun {
  id: string;
  processing_job_id: string | null;
  uploaded_file_id: string | null;
  source_analysis_run_id?: string | null;
  dataset: string;
  run_id: string;
  baseline_run_id: string | null;
  investigation_mode?: string;
  cutoff_timestamp?: string | null;
  status: string;
  current_phase: string;
  progress: number;
  config: Record<string, unknown>;
  analysis_plan: Record<string, unknown>;
  schema_profile: Record<string, unknown>;
  artifact_paths: Record<string, string>;
  total_anomalies: number;
  verified_anomalies: number;
  unresolved_findings: number;
  correlated_incidents?: number;
  predicted_risks?: number;
  recommendations_count?: number;
  tool_call_count: number;
  llm_call_count: number;
  error_message: string | null;
  cancel_requested: boolean;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  duration_seconds: number | null;
}

export interface AgentToolCallItem {
  id?: string;
  tool_name: string;
  sanitized_args: Record<string, unknown>;
  output_summary: Record<string, unknown>;
  status: string;
  latency_ms: number;
  created_at?: string;
}

export interface AgentDecisionTrace {
  id: string;
  agent_name: string;
  execution_id: string;
  parent_task: string | null;
  parallel_group: string | null;
  status: string;
  routing_decision: Record<string, unknown> | null;
  decision_summary: string;
  findings_produced: number;
  evidence_requested: Array<Record<string, unknown>> | null;
  validation_result: Record<string, unknown> | null;
  retry_attempt: number;
  llm_model: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  latency_ms: number;
  started_at: string;
  completed_at: string | null;
  tool_calls: AgentToolCallItem[];
}

export interface AgentStatusNode {
  agent_name: string;
  status: string;
  current_task: string | null;
  latest_tool: string | null;
  tool_calls_count: number;
  duration_ms: number;
  findings_count: number;
  retries: number;
  parallel_group: string | null;
  decisions: Array<{
    id: string;
    decision_summary: string;
    routing_decision: Record<string, unknown> | null;
    validation_result: Record<string, unknown> | null;
    evidence_requested: Array<Record<string, unknown>> | null;
    latency_ms: number;
    retry_attempt: number;
    tool_calls: AgentToolCallItem[];
  }>;
}

export interface AgentsGraphPayload {
  analysis_run_id: string;
  status: string;
  agents: Record<string, AgentStatusNode>;
  has_reinvestigation: boolean;
}

export interface AnomalyMetricDeviation {
  name: string;
  baseline: number | null;
  observed: number | null;
  unit: string | null;
  observation_count: number;
  deviation_percent: number | null;
}

export interface AnomalyItem {
  id: string;
  anomaly_id: string;
  dataset: string;
  run_id: string;
  title: string;
  anomaly_type: string;
  affected_service: string;
  affected_component: string | null;
  window_start: string | null;
  window_end: string | null;
  severity: "low" | "medium" | "high" | "critical";
  anomaly_score: number;
  detected_by: string[];
  metrics: AnomalyMetricDeviation[];
  supporting_log_ids: string[];
  evidence_summary: string;
  early_warning_signal: boolean;
  validation_status: string;
  limitations: string[];
}

export interface AnomalyEvidenceRow {
  log_id: string;
  source_file: string;
  line_number: number;
  timestamp: string | null;
  service: string | null;
  component: string | null;
  level: string | null;
  raw_log: string;
}

export interface AnomalyDetailResponse {
  anomaly: AnomalyItem;
  validation_history: Array<{
    attempt_number: number;
    validation_status: string;
    verified_claims: string[];
    unsupported_claims: string[];
    requested_reinvestigation: Record<string, unknown> | null;
  }>;
  evidence: AnomalyEvidenceRow[];
}

export interface EventTemplateItem {
  event_id: string;
  service: string;
  template_text: string;
  count: number;
  is_rare: boolean;
  is_novel: boolean;
  first_seen_at: string | null;
  last_seen_at: string | null;
  semantic_novelty_score: number;
  similarity_score: number | null;
  classification: {
    event_id: string;
    event_name: string;
    event_type: string;
    severity_hint: string;
    domain_meaning: string;
    is_error_signal: boolean;
    classification_confidence: string;
    classification_source: string;
    cache_hit?: boolean;
  } | null;
}

export interface MetricFeatureDefinition {
  feature_name: string;
  source_field: string;
  aggregation: string;
  unit: string | null;
  rationale: string;
  selected_by: string;
  availability_pct: number;
}

export interface FeatureWindowRow {
  dataset: string;
  run_id: string;
  service: string;
  window_seconds: number;
  window_start_epoch: number;
  window_start: string;
  window_end: string;
  in_reference_split: boolean;
  log_count: number;
  log_rate_per_sec: number;
  error_count: number;
  error_rate: number | null;
  warning_count: number;
  warning_rate: number | null;
  critical_count: number;
  timeout_count: number;
  failure_event_count: number;
  unique_event_count: number;
  unseen_event_count: number;
  http_request_count: number;
  http_4xx_rate: number | null;
  http_5xx_rate: number | null;
  latency_obs_count: number;
  latency_mean_ms: number | null;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  latency_max_ms: number | null;
  operation_duration_obs_count: number;
  operation_duration_mean_ms: number | null;
  operation_duration_p95_ms: number | null;
  dynamic_metrics_json: string;
  sample_log_ids_json: string;
}

export interface BaselineItem {
  id: string;
  dataset: string;
  service: string;
  window_seconds: number;
  reference_type: string;
  reference_period_start: string | null;
  reference_period_end: string | null;
  window_count: number;
  feature_stats: Record<
    string,
    {
      count: number;
      median: number;
      mad: number;
      mean: number;
      std: number;
      iqr: number;
      p50: number;
      p95: number;
      p99: number;
      min: number;
      max: number;
    }
  >;
  limitations: string[];
}

export interface Day1SummaryPayload {
  analysis_run_id: string;
  scope: string;
  executive_summary: string;
  dataset_overview: {
    dataset: string;
    run_id: string;
    total_records: number;
    services: Array<{ service: string; count: number }>;
    canonical_metrics: string[];
    dynamic_metrics: string[];
  };
  analysis_methods_used: string[];
  analysis_methods_skipped: Array<{ method: string; reason: string }>;
  baseline_period: { reference_type: string; start: string | null; end: string | null };
  evaluation_period: { start: string | null; end: string | null; duration_seconds: number | null };
  top_validated_anomalies: AnomalyItem[];
  affected_services: string[];
  affected_components: string[];
  observed_early_warning_signals: Array<{
    anomaly_id: string;
    title: string;
    service: string;
    component: string | null;
    severity: string;
    window_start: string | null;
    window_end: string | null;
    supporting_log_ids: string[];
  }>;
  unresolved_findings: AnomalyItem[];
  data_quality_limitations: string[];
  agent_execution_statistics: Record<string, unknown>;
  day2_handoff: {
    ready_for_day2: boolean;
    artifact_paths: Record<string, string>;
    verified_anomaly_ids: string[];
    affected_services: string[];
    time_windows_with_signals: Array<{
      anomaly_id: string;
      service: string;
      window_start: string | null;
      window_end: string | null;
    }>;
    novel_event_ids: string[];
    limitations_to_respect: string[];
  };
}

// ---------- Day 2 Correlation, Prediction, Recommendation & Advisor Types ----------

export interface CorrelationRelationshipItem {
  source_node: string;
  target_node: string;
  source_type: string;
  target_type: string;
  relationship_type: string;
  evidence_status: "observed" | "inferred";
  relationship_score: number;
  time_delta_seconds: number | null;
  evidence_refs: string[];
  explanation: string;
}

export interface IncidentTimelineEvent {
  sequence_index: number;
  timestamp: string | null;
  log_id: string | null;
  anomaly_id: string | null;
  service: string;
  component: string | null;
  level: string | null;
  event_id: string | null;
  request_id: string | null;
  resource_ids: string[];
  evidence_status: "observed" | "inferred";
  summary: string;
  raw_log_excerpt: string;
}

export interface CorrelatedIncidentItem {
  id: string;
  analysis_run_id: string;
  incident_id: string;
  dataset: string;
  run_id: string;
  title: string;
  incident_type: string;
  status: string;
  severity: "low" | "medium" | "high" | "critical";
  confidence_score: number;
  confidence_rationale: string;
  related_anomaly_ids: string[];
  affected_services: string[];
  affected_components: string[];
  start_timestamp: string | null;
  end_timestamp: string | null;
  context_enrichment: Record<string, {
    service: string;
    components: string[];
    hosts: string[];
    environment: string;
    version: string;
    observed_dependencies: Array<{ target_service: string; evidence_status: string; description: string }>;
  }>;
  possible_initiating_event: Record<string, unknown>;
  possible_propagation_sequence: Array<Record<string, unknown>>;
  alternative_explanations: string[];
  missing_context: string[];
  evidence_references: string[];
  relationship_graph: {
    nodes: Array<{
      id: string;
      node_type: string;
      label: string;
      service?: string | null;
      severity?: string | null;
      timestamp?: string | null;
    }>;
    edges: CorrelationRelationshipItem[];
  };
  relationships: CorrelationRelationshipItem[];
  event_timeline: IncidentTimelineEvent[];
  validation_status: string;
  limitations: string[];
}

export interface ForecastPointItem {
  timestamp: string;
  horizon_minutes: number;
  value: number;
  lower: number | null;
  upper: number | null;
  threshold: number | null;
  breaches_threshold: boolean;
}

export interface MetricForecastItem {
  service: string;
  metric_name: string;
  model_name: string;
  window_seconds: number;
  threshold_value: number | null;
  predicted_breach_timestamp: string | null;
  backtest_mae: number | null;
  backtest_rmse: number | null;
  history_points: Array<{ timestamp: string; value: number }>;
  forecast_points: ForecastPointItem[];
}

export interface PredictionRecordItem {
  id: string;
  prediction_id: string;
  prediction_timestamp: string | null;
  cutoff_timestamp: string | null;
  affected_service: string;
  prediction_type: "forecast_threshold_breach" | "emerging_risk" | "ongoing_incident_excluded" | "abstained";
  predicted_issue: string;
  forecast_horizon_minutes: number;
  risk_level: "high" | "medium" | "low" | "abstained";
  risk_score: number;
  score_type: "heuristic_risk";
  forecast_metrics: MetricForecastItem[];
  precursor_signals: Array<{
    signal_type: string;
    service: string;
    description: string;
    observed_count: number;
    supporting_log_ids: string[];
  }>;
  supporting_anomaly_ids: string[];
  supporting_log_ids: string[];
  model_used: string;
  confidence_rationale: string;
  limitations: string[];
  validation_status: string;
  replay_actual_outcome: {
    cutoff_timestamp: string;
    post_cutoff_fault_count: number;
    subsequent_incident_observed: boolean;
    first_subsequent_fault_timestamp: string | null;
    actual_lead_time_minutes: number | null;
    sample_subsequent_log_ids: string[];
  } | null;
}

export interface RiskAssessmentItem {
  service: string;
  score_type: "heuristic_risk";
  composite_risk_score: number;
  risk_level: "high" | "medium" | "low" | "abstained";
  component_scores: Record<string, number>;
  abstained: boolean;
  abstain_reason: string | null;
  limitations: string[];
}

export interface PredictionsPayload {
  analysis_run_id: string;
  prediction_run: {
    cutoff_timestamp: string | null;
    horizon_minutes: number[];
    selected_model: string;
    data_sufficiency_status: string;
    backtest_summary: Record<string, unknown>;
    supervised_status: string;
    supervised_reason: string;
    limitations: string[];
  } | null;
  risk_assessments: RiskAssessmentItem[];
  items: PredictionRecordItem[];
}

export interface RecommendationRecordItem {
  id: string;
  recommendation_id: string;
  incident_id: string | null;
  prediction_id: string | null;
  anomaly_id: string | null;
  priority: "critical" | "high" | "medium" | "low";
  action_type: "diagnostic" | "mitigation";
  action: string;
  justification: string;
  expected_impact: string;
  preconditions: string[];
  verification_steps: string[];
  possible_risks: string[];
  requires_human_approval: boolean;
  supporting_log_ids: string[];
  supporting_prediction_ids: string[];
  knowledge_source: string;
  confidence_rationale: string;
  limitations: string[];
  validation_status: string;
}

export interface AdvisorMessageItem {
  id: string;
  session_id: string;
  analysis_run_id: string;
  role: "user" | "assistant";
  content: string;
  cited_evidence: {
    log_ids?: string[];
    anomaly_ids?: string[];
    incident_ids?: string[];
    prediction_ids?: string[];
    recommendation_ids?: string[];
  };
  unavailable_info: string[];
  needs_clarification: boolean;
  llm_model: string | null;
  total_tokens: number | null;
  latency_ms: number;
  tool_calls: AgentToolCallItem[];
  created_at: string;
}

export interface AdvisorSessionItem {
  id: string;
  analysis_run_id: string;
  dataset: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: AdvisorMessageItem[];
}
