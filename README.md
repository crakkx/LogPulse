# LogPulse — Predictive Incident Intelligence & Adaptive Log Platform
# Live URL: https://con-gardens-countries-unsubscribe.trycloudflare.com
LogPulse combines adaptive LLM-assisted log extraction, multi-agent anomaly detection (Day 1), and predictive incident intelligence (Day 2: cross-service correlation, causal time-series forecasting & historical replay, evidence-grounded recommendations, and a read-only Conversational Operational Advisor).

## Core Architectural Principle

- **LLM discovers rules, never parses bulk logs:** An LLM (default: **Mistral Large** via Mistral's OpenAI-compatible API, or local **Ollama**) is invoked **only** when a previously unseen log format is encountered, validation fails, format drift requires new rule discovery, or during bounded multi-agent synthesis/critic review.
- **Deterministic execution at scale:** Once a candidate parser passes held-out validation (`>= 95%` default threshold) and security checks (bounded regex execution timeouts, ReDoS prevention, zero executable code), it is persisted in **PostgreSQL** and reused deterministically across all subsequent uploads with **zero LLM calls**.
- **Duplicate pattern & file protection:** Canonicalized `pattern_fingerprint` hashing and `file_hash` format-matching guarantee that uploading the same log file twice—or uploading a new file with an already-learned format—reuses the existing parser rather than creating duplicate regex patterns.
- **Canonical 28-column schema preserved:** Existing OpenStack, HDFS, and BGL extraction logic from `scripts/logpulse_parse.py` is preserved with exact behavioral parity, while newly discovered domain attributes (e.g., `trace_id`, `retry_count`, `queue_depth`, `cpu_usage_percent`) are registered in `schema_fields` and stored in `attributes` JSON.
- **Evidence-first multi-agent discipline:** Every anomaly, correlated incident edge (`observed` vs `inferred`), forecast (`heuristic_risk` vs calibrated probability, never leaking past `cutoff_timestamp`), and recommendation (diagnostics before approval-gated mitigations) is deterministically verified against raw logs/DuckDB before entering final reports.

---

## Repository Layout

```text
LogPulse/
├── backend/
│   ├── alembic/                  # Alembic migrations (PostgreSQL & SQLite compatible)
│   ├── app/
│   │   ├── agents/               # Supervisor, Ingestion, Log Analysis, Metric Intelligence, Correlation, Prediction, Recommendation, Evidence & Insight, Advisor
│   │   ├── api/routes/           # FastAPI routes (uploads, jobs, SSE, parsers, schema, exploration, analysis, investigations, advisor, health)
│   │   ├── core/                 # Settings, 28 canonical fields, security & path guards
│   │   ├── db/                   # SQLAlchemy 2.0 engine, WAL SQLite guard, compatibility & session management
│   │   ├── llm/                  # Mistral / OpenAI-compat / Ollama providers, sanitizer, discovery loop
│   │   ├── models/               # ORM models covering parsers, Day 1 observability/anomalies, and Day 2 incidents/predictions/recommendations/advisor
│   │   ├── orchestration/        # LangGraph workflow graph, bounded state reducers & runner
│   │   ├── parsers/              # Built-in (OpenStack, HDFS, BGL, Apache/Nginx, Syslog, K8s, Docker, Java, Python) + GenericEngine + safe_regex
│   │   ├── services/             # Ingestion, Exploration, Event Intelligence, Features, Baselines, Detectors, Correlation, Prediction/Replay, Recommendation, Evidence, Reporting
│   │   ├── tools/                # Traced agent toolkits (event, metric, correlation, prediction, recommendation, evidence, advisor)
│   │   └── workers/              # Redis + RQ background worker & queue dispatcher
│   ├── tests/                    # Pytest test suite + unseen custom app log fixtures
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/                     # Next.js (App Router, TypeScript, Tailwind CSS, Recharts, Lucide)
├── data/                         # Runtime artifacts (raw, processed, rejected, reports)
├── scripts/
│   ├── logpulse_parse.py         # Preserved Milestone 1 CLI parser
│   ├── logpulse_explore.py       # Preserved Milestone 1 CLI explorer
│   ├── demo_pipeline.py          # End-to-end CLI pipeline runner
│   └── run_local.sh              # Local dev runner (backend + frontend)
├── docker-compose.yml
├── .env.example
└── .env                          # Local configuration (ignored by Git)
```

---

## Quick Start

### 1. Configure your Mistral API Key

Open `.env` at the repository root (created from `.env.example`) and set your Mistral API key:

```dotenv
LLM_PROVIDER=mistral
LLM_MODEL=mistral-large-latest
MISTRAL_API_KEY=your_actual_mistral_api_key_here
```

To run completely offline on sensitive logs with local **Ollama**:

```dotenv
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1:8b
```

---

### 2. Run with Docker Compose (Recommended for full PostgreSQL + Redis + RQ stack)

Ensure Docker Desktop is running, then launch all services:

```bash
docker compose up --build
```

Services exposed:
- **Next.js Frontend:** `http://localhost:3000`
- **FastAPI Backend & OpenAPI Docs:** `http://localhost:8000` (`http://localhost:8000/docs`)
- **PostgreSQL:** `localhost:5432`
- **Redis:** `localhost:6379`

---

### 3. Run Locally Without Docker (Dev / Testing)

```bash
# 1. Start Backend + Frontend with SQLite fallback & local background tasks
./scripts/run_local.sh
```

Or run components individually:

```bash
# Backend
cd backend
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# RQ Worker (when Redis is running)
cd backend
python3 -m app.workers.worker

# Frontend
cd frontend
npm run dev
```

---

## CLI End-to-End Demo & Real LLM Verification

Built-in format (0 LLM calls):

```bash
python3 scripts/demo_pipeline.py --input raw/openstack_normal1.log --run-id openstack_demo
```

Unseen custom format with real Mistral Large (after putting your key in `.env`):

```bash
# 1st upload: invokes Mistral Large once, validates on held-out lines, registers trace_id/retry_count/queue_depth
python3 scripts/demo_pipeline.py --input backend/tests/fixtures/custom_app_sample.log --run-id custom_1

# Day 1 Multi-Agent Anomaly & Early Warning Analysis (52k OpenStack CSV)
python3 scripts/demo_day1_analysis.py --csv processed/openstack.csv --dataset openstack --run-id openstack_52k

# Unified Day 1 + Day 2 Investigation (Correlation, Prediction, Recommendation, Critic & Final Report)
python3 scripts/demo_day2_investigation.py --csv processed/openstack.csv --dataset openstack --run-id openstack_day2

# Leak-free Historical Replay (hides logs > cutoff until post-prediction evaluation)
python3 scripts/demo_day2_investigation.py --csv processed/openstack.csv --dataset openstack --run-id openstack_replay --cutoff 2017-05-16T06:24:00 --no-llm

# Or ingest raw log + run full Day 1 Multi-Agent workflow end-to-end
python3 scripts/demo_day1_analysis.py --input raw/openstack_normal1.log --run-id openstack_raw
```

---

## Automated Tests

Run the full Pytest suite (covers OpenStack 52,311-record exact parity, HDFS & BGL parity, format detection, mocked LLM discovery, refinement retries, duplicate pattern deduplication, dynamic field discovery, ReDoS/timeout guards, multiline stack traces, mixed-format logs, format drift detection, CSV exports, Day 1 LangGraph multi-agent orchestration, Drain3 + embeddings + statistical + IsolationForest detectors, DuckDB evidence verification, retry bounds, and all FastAPI endpoints):

```bash
cd backend
python3 -m pytest -v tests/
```

---

## Frontend Pages

### Adaptive Ingestion & Schema Governance
1. **Overview (`/`)**: Platform KPIs, parser reuse chart, and recent processing jobs.
2. **Upload & Extract (`/upload`)**: Drag-and-drop upload, manual parser override, 9-stage live pipeline visualizer, SSE progress, LLM fallback indicator, and retry controls.
3. **Extraction Results (`/results` & `/results/[jobId]`)**: Searchable/filterable structured log table, column visibility selector, side-by-side Raw vs Extracted record comparison modal, Canonical (28-col) & Extended CSV downloads, and Rejections JSONL download.
4. **Exploration Dashboard (`/explore`)**: Time-series volume/error trends, service/component distributions, severity breakdowns, heuristic event categories, conditional HTTP & dynamic metric histograms/percentiles, field coverage bars, frequent masked patterns, and Markdown report export.
5. **Parser Registry (`/parsers`)**: Inspect regex/JSON configs, field mappings, validation reports, failed examples, version history activation, and a **Live Regex Sandbox**.
6. **Schema Registry (`/schema`)**: Clear distinction between the 28 Canonical Fields and dynamically discovered attributes.
7. **Processing History (`/history`)**: Filterable audit history of uploads, coverage, LLM usage, drift warnings, and output artifacts.

### Unified Day 1 & Day 2 Multi-Agent Intelligence (`/analysis/*`)

8. **AI Control Center (`/analysis`)**: Launch Day 1, Unified Day 1+2, Day 2 (with `source_analysis_run_id` artifact reuse), or Historical Replay (`cutoff_timestamp`) investigations, configure window sizes / Isolation Forest / LLM caching / retry budgets, and monitor or cancel runs.
9. **Live Multi-Agent Orchestration (`/analysis/orchestration`)**: Real-time `@xyflow/react` LangGraph workflow topology (`Supervisor -> Ingestion -> [Log Analysis || Metric Intelligence] -> Evidence & Insight -> [Correlation || Prediction] -> Recommendation -> Day 2 Review / Advisor`) with SSE state updates, targeted reinvestigation edges, and clickable agent/tool-call trace inspector.
10. **Anomaly Dashboard (`/analysis/anomalies`)**: Filterable anomalies table, Recharts severity/service/window intensity charts, detector badges, and validation status.
11. **Incident Correlations (`/analysis/correlations`)**: Multi-signal NetworkX correlation explorer (`request_id`, `resource_ids`, `execution_id`, dependency cues, template similarity, temporal proximity with strict `observed` vs `inferred` edge honesty), interactive `@xyflow/react` entity-event relationship graph, and chronological incident timelines.
12. **Predictions & Heuristic Risk (`/analysis/predictions`)**: Strictly causal time-window forecasting (`naive_last`, `ewma_trend`, `holt_linear`, `ar_lag2`) with rolling-origin MAE/RMSE backtesting, ongoing-incident separation (`ongoing_incident_excluded`), interpretable `0-100` `heuristic_risk` scoring, explicit abstention when data is sparse, and leak-free Historical Replay post-cutoff outcome verification.
13. **Actionable Recommendations (`/analysis/recommendations`)**: Evidence-grounded troubleshooting actions ranked with safe **Diagnostic** steps prior to **Human Approval Required** mitigations (automatic execution disabled), complete with preconditions, verification steps, possible risks, and cited log IDs.
14. **Conversational AI Advisor (`/analysis/advisor`)**: Run-isolated, read-only multi-turn tool-calling operational assistant (18 tools over raw logs, anomalies, incident timelines/graphs, forecasts, and recommendations) that refuses unavailable metrics and resists prompt injection inside untrusted log messages.
15. **Event Intelligence (`/analysis/events`)**: Drain3 mined templates, PostgreSQL-cached LLM classifications vs deterministic fallback labels, semantic novelty scores, and cosine similarity search.
16. **Metric Intelligence (`/analysis/metrics`)**: Agent-selected features, explicit `null` vs `0` telemetry availability tracking, chronological baselines, and Isolation Forest parameter inspection.
17. **Anomaly Evidence Explorer (`/analysis/evidence` & `/analysis/anomalies/[anomalyId]`)**: Side-by-side raw CSV log provenance (`log_id`, `source_file`, `line_number`, `raw_log`), recalculated window metrics, and validation history.
18. **Investigation Reports (`/analysis/summary`)**: Executive summary (`final_report.md` / `final_report.json` + `day1_summary`), Day 2 counts, methods applied vs skipped, limitations, early warning signals, and artifact downloads.

## Key API Endpoints

- **Day 1 Analysis (`/api/v1/analysis`):** `POST /runs`, `GET /runs`, `GET /runs/{run_id}`, `POST /runs/{run_id}/cancel`, `GET /runs/{run_id}/events` (SSE), `GET /runs/{run_id}/trace`, `GET /runs/{run_id}/agents`, `GET /runs/{run_id}/anomalies`, `GET /runs/{run_id}/templates`, `GET /runs/{run_id}/metrics`, `GET /runs/{run_id}/baselines`, `GET /runs/{run_id}/features`, `GET /runs/{run_id}/summary`, `GET /runs/{run_id}/download`
- **Day 2 Investigations (`/api/v1`):** `POST /investigations`, `GET /investigations`, `GET /investigations/{run_id}`, `GET /investigations/{run_id}/incidents`, `GET /investigations/{run_id}/predictions`, `GET /investigations/{run_id}/recommendations`, `GET /investigations/{run_id}/summary`, `GET /investigations/{run_id}/trace`, `GET /investigations/{run_id}/download`, `GET /incidents/{incident_id}`, `GET /incidents/{incident_id}/timeline`, `GET /incidents/{incident_id}/graph`, `GET /incidents/{incident_id}/evidence`
- **Conversational Advisor (`/api/v1/advisor`):** `POST /sessions`, `GET /sessions`, `GET /sessions/{session_id}/messages`, `POST /sessions/{session_id}/messages`, `POST /sessions/{session_id}/messages/stream`
