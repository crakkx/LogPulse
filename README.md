# LogPulse — Adaptive LLM-Assisted Universal Log Extraction Platform

LogPulse upgrades static, hard-coded log parsers into a production-oriented **adaptive log ingestion, rule discovery, validation, and operational intelligence** platform.

## Core Architectural Principle

- **LLM discovers rules, never parses bulk logs:** An LLM (default: **Mistral Large** via Mistral's OpenAI-compatible API, or local **Ollama**) is invoked **only** when a previously unseen log format is encountered, validation fails, or format drift requires new rule discovery.
- **Deterministic execution at scale:** Once a candidate parser passes held-out validation (`>= 95%` default threshold) and security checks (bounded regex execution timeouts, ReDoS prevention, zero executable code), it is persisted in **PostgreSQL** and reused deterministically across all subsequent uploads with **zero LLM calls**.
- **Duplicate pattern & file protection:** Canonicalized `pattern_fingerprint` hashing and `file_hash` format-matching guarantee that uploading the same log file twice—or uploading a new file with an already-learned format—reuses the existing parser rather than creating duplicate regex patterns.
- **Canonical 28-column schema preserved:** Existing OpenStack, HDFS, and BGL extraction logic from `scripts/logpulse_parse.py` is preserved with exact behavioral parity, while newly discovered domain attributes (e.g., `trace_id`, `retry_count`, `queue_depth`, `cpu_usage_percent`) are registered in `schema_fields` and stored in `attributes` JSON.

---

## Repository Layout

```text
LogPulse/
├── backend/
│   ├── alembic/                  # Alembic migrations (PostgreSQL & SQLite compatible)
│   ├── app/
│   │   ├── api/routes/           # FastAPI routes (uploads, jobs, SSE, parsers, schema, exploration, health)
│   │   ├── core/                 # Settings, 28 canonical fields, security & path guards
│   │   ├── db/                   # SQLAlchemy 2.0 engine & session management
│   │   ├── llm/                  # Mistral / OpenAI-compat / Ollama providers, sanitizer, discovery loop
│   │   ├── models/               # 9 ORM models (log_formats, parser_versions, schema_fields, jobs, runs)
│   │   ├── parsers/              # Built-in (OpenStack, HDFS, BGL, Apache/Nginx, Syslog, K8s, Docker, Java, Python) + GenericEngine + safe_regex
│   │   ├── schemas/              # Pydantic contracts for declarative parser configs & API payloads
│   │   ├── services/             # Sampler, FormatDetection, ParserRegistry, SchemaRegistry, Validator, Exploration, CSV Export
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

### Day 1 Multi-Agent Log Intelligence (`/analysis/*`)
> **Strict Day 1 Scope:** Detects unusual event templates, error/HTTP 5xx spikes, latency degradation, and evidence-backed early warning signals across isolated services. Cross-service root cause analysis, future prediction, and remediation belong to Day 2.

8. **AI Control Center (`/analysis`)**: Launch Day 1 multi-agent runs on completed extraction jobs or raw uploads, configure window sizes / Isolation Forest / LLM caching / retry budgets, and monitor or cancel runs.
9. **Live Multi-Agent Orchestration (`/analysis/orchestration`)**: Real-time `@xyflow/react` LangGraph workflow topology (`Supervisor -> Ingestion -> [Log Analysis || Metric Intelligence] -> Evidence & Insight`) with SSE state updates, targeted reinvestigation edges, and clickable agent/tool-call trace inspector.
10. **Anomaly Dashboard (`/analysis/anomalies`)**: Filterable anomalies table, Recharts severity/service/window intensity charts, detector badges, and validation status.
11. **Event Intelligence (`/analysis/events`)**: Drain3 mined templates, PostgreSQL-cached LLM classifications vs deterministic fallback labels, semantic novelty scores, and cosine similarity search.
12. **Metric Intelligence (`/analysis/metrics`)**: Agent-selected features, explicit `null` vs `0` telemetry availability tracking, chronological baselines, and Isolation Forest parameter inspection.
13. **Anomaly Evidence Explorer (`/analysis/evidence` & `/analysis/anomalies/[anomalyId]`)**: Side-by-side raw CSV log provenance (`log_id`, `source_file`, `line_number`, `raw_log`), recalculated window metrics, and validation history.
14. **Day 1 Summary & Day 2 Handoff (`/analysis/summary`)**: Executive summary, methods applied vs skipped, limitations, early warning signals, Day 2 structured handoff JSON, and Markdown/JSON report downloads.
