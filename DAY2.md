# LogPulse — Day 2: Correlation, Prediction, Recommendation, Evidence Review & Advisor

Day 2 runs **on top of a finished Day 1 run**: it reads the files Day 1 wrote to
`data/analysis/<analysis_run_id>/` and writes results to `data/analysis/<analysis_run_id>/day2/`.
It does not re-parse logs, does not modify Day 1 code, and adds **no database tables** (Day 2
results are JSON artifacts; the existing `analysis_runs` table is reused), so it works the same on
SQLite (local) and PostgreSQL (Docker).

## One-click flow

`/analyze` page (or `POST /api/v1/day2/pipeline`): upload any log → format detection + parsing
(built-in or LLM-learned parser, Day 1) → Day 1 agents → Day 2 agents → dashboard + advisor.
Runs in the RQ worker when Redis is up (Docker), otherwise as a background task.

## Workflow (LangGraph, `backend/app/day2/workflow.py`)

```
Supervisor ─┬─> Correlation ─┐
            └─> Prediction ──┴─> fan-in ─> Supervisor ─> Recommendation ─> Evidence review ─> Supervisor ─> Finalize
                                               ^                                                  │
                                               └──────── targeted reinvestigation (bounded) ──────┘
Advisor: separate interactive workflow over the saved results (never re-runs the pipeline).
```

| Agent | Responsibility | How |
|---|---|---|
| Supervisor | Plan, skip agents with no input, parallel dispatch, route review failures to the one responsible agent, retry budget, publish | deterministic rules |
| Correlation | Incidents, timelines, relationship graph, possible initiating event, alternatives, missing context, recurrence | links: `same_request`, `same_resource` (observed, strong); `same_event_type` (observed) / `semantic_similarity` (inferred, Day 1 template embeddings) within a time gap; `temporal_proximity` (inferred, weak); `possible_propagation` (inferred) |
| Prediction | Ongoing incident vs forecast threshold breach vs emerging risk vs ML-predicted incident; abstains when history is short | naive / EWMA / Holt forecasts chosen by backtest MAE, uncertainty band, 1/5/10/15-min horizons; XGBoost only with enough labels and only used if it beats a persistence baseline; heuristic risk score 0–100 (not a probability) |
| Recommendation | Diagnostics first, then mitigations needing human approval; impact, preconditions, risks, verification; history | generic troubleshooting KB (`backend/app/day2/knowledge/troubleshooting_kb.json`, 14 playbooks); LLM may only explain, never add actions; recovery time always "unknown" |
| Evidence & Insight review | Deterministic checks of every incident, prediction and action; optional LLM critic that cannot override | identifiers really shared, chronology, qualified causality, risk score recomputed, no future-data, actions exist in KB, approval flags, evidence ids exist |
| Advisor | Q&A with citations | hybrid: keyword router pre-fetches the right read-only tools (1 LLM call), LLM may call up to 3 more tools; cited ids checked; logs treated as untrusted data; rule-based answers without an LLM; sessions saved in `data/advisor_sessions/` |

## Run it

```bash
# raw log -> Day 1 -> Day 2 (any supported or unknown format)
python scripts/demo_day2_analysis.py --input data/raw/openstack_normal1.log --run-id demo
# Day 2 on the latest finished Day 1 run, then ask a question
python scripts/demo_day2_analysis.py --ask "What should I do first?"
# leakage-free replay: only data up to a time is visible, outcomes scored afterwards
python scripts/demo_day2_analysis.py --as-of 2017-05-16T03:00:00
# check the LLM key in .env
python scripts/check_llm.py
```

LLM provider (`.env`): Mistral (`LLM_PROVIDER=mistral`, `MISTRAL_API_KEY`) or NVIDIA Nemotron
(`LLM_PROVIDER=openai`, `OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1`, `OPENAI_API_KEY=nvapi-...`,
`LLM_MODEL=nvidia/nemotron-3-super-120b-a12b`). Everything still runs without an LLM.

Website pages: **Analyze (1-click)**, **Day 2 Intelligence** → Overview · Incidents · Predictions & Risk ·
Recommendations · Advisor.

API (`/api/v1/day2`): `GET /runs`, `POST /runs/{id}/run` (`use_llm`, `as_of`, `horizon_windows`, `gap_seconds`),
`GET /runs/{id}/summary|incidents|incidents/{inc}|predictions|recommendations|validation|trace|report.md`,
`POST /pipeline`, `GET /pipeline/{id}`, `POST /advisor/sessions`, `POST|GET /advisor/sessions/{sid}/messages`.

## SQLite (local, no Docker)

Day 1 runs two agents in parallel that both write; on SQLite this intermittently fails with
`database is locked` (also seen in the original Day 1 tests). Start the backend through the opt-in
wrapper, which turns on WAL + queued writers for analysis jobs only (no effect on PostgreSQL):

```bash
cd backend && python ../scripts/sqlite_safe.py -m uvicorn app.main:app --port 8000
```

## Tests

```bash
cd backend && python -m pytest -q tests/test_day2.py   # 18 tests on synthetic, labelled fixtures; mocked LLMs
```
