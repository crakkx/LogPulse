"""Day 2 LangGraph workflow.

    Supervisor ─┬─> Correlation ─┐
                └─> Prediction ──┴─> fan-in review ─> Supervisor ─> Recommendation ─> Evidence review
                                                          ^                                   │
                                                          └──── targeted reinvestigation ─────┘
                                                                     (bounded)       ─> Finalize

The supervisor routes with deterministic rules: it skips agents that have nothing to work on,
runs independent agents in parallel, sends failed findings back to only the responsible agent
(bounded retries), and publishes the report with unresolved findings marked as such.
LLMs are optional: recommendation explanations, the evidence critic and the executive summary.
"""
import json
import operator
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from app.day2.artifacts import Day1Run, load_day1_run, to_epoch
from app.day2.correlation_agent import run_correlation_agent
from app.day2.forecasting import MIN_POINTS
from app.day2.prediction_agent import run_prediction_agent
from app.day2.recommendation_agent import run_recommendation_agent
from app.day2.validation_agent import run_validation_agent
from app.llm.providers.base import BaseLLMProvider

DAY2_SCOPE = "Day 2 — event correlation, incident prediction, recommendations and advisor, built on verified Day 1 anomalies."

AGENT_TOOLS = {
    "correlation": ["get_verified_anomalies", "trace_request", "trace_resource", "search_similar_events", "build_event_graph", "build_event_timeline"],
    "prediction": ["get_window_features", "inspect_history_availability", "backtest_forecast", "forecast_metric", "estimate_threshold_crossing", "calculate_risk_score"],
    "recommendation": ["get_incident_details", "get_prediction_details", "search_troubleshooting_knowledge", "inspect_historical_outcomes", "assess_action_risk"],
    "evidence_insight_review": ["verify_relationship", "recompute_risk_score", "check_evidence_references", "check_action_preconditions"],
}


def _merge_dict(a: Dict[str, int], b: Dict[str, int]) -> Dict[str, int]:
    out = dict(a or {})
    out.update(b or {})
    return out


class Day2State(TypedDict, total=False):
    analysis_run_id: str
    config: Dict[str, Any]
    plan: Dict[str, Any]
    correlation: Dict[str, Any]
    prediction: Dict[str, Any]
    recommendation: Dict[str, Any]
    validation: Dict[str, Any]
    decision: str
    reinvestigate: List[str]
    retries: Annotated[Dict[str, int], _merge_dict]
    trace: Annotated[List[Dict[str, Any]], operator.add]
    summary_path: str


def _trace(agent: str, task: str, t0: float, summary: str, group: Optional[str] = None, parent: Optional[str] = None,
           tools: Optional[List[str]] = None) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "agent": agent,
        "task": task,
        "parent_task": parent,
        "parallel_group": group,
        "tools": tools or [],
        "finished_at": now.isoformat(),
        "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
        "summary": summary,
    }


def build_day2_graph(run: Day1Run, provider: Optional[BaseLLMProvider], use_llm: bool, out_dir: Path):
    max_retries = 1

    def supervisor(state: Day2State) -> Dict[str, Any]:
        t0 = time.perf_counter()
        cfg = state.get("config") or {}
        retries = state.get("retries") or {}
        corr, pred, rec, val = state.get("correlation"), state.get("prediction"), state.get("recommendation"), state.get("validation")
        upd: Dict[str, Any] = {}
        if corr is None and pred is None:
            n_anoms = len(run.all_anomalies)
            n_windows = len(run.window_rows)
            plan = {
                "run_correlation": n_anoms > 0,
                "run_prediction": n_windows >= MIN_POINTS,
                "reuse_day1_artifacts": True,
                "reasons": [
                    f"{n_anoms} Day 1 anomalies available" + ("" if n_anoms else " — correlation skipped"),
                    f"{n_windows} feature windows available" + ("" if n_windows >= MIN_POINTS else " — prediction abstains (insufficient history)"),
                ],
            }
            upd["plan"] = plan
            decision = "dispatch"
            why = "Reusing Day 1 artifacts; " + "; ".join(plan["reasons"])
            if not plan["run_correlation"]:
                upd["correlation"] = {"agent": "correlation", "status": "skipped", "incidents": [], "timeline": [], "incident_count": 0,
                                      "limitations": ["No Day 1 anomalies to correlate."]}
            if not plan["run_prediction"]:
                upd["prediction"] = {"agent": "prediction", "status": "abstained", "predictions": [], "service_risk": [], "forecasts": [],
                                     "supervised": {"status": "skipped", "reason": "insufficient history"},
                                     "abstentions": [{"scope": "all", "reason": f"Only {n_windows} feature windows."}], "limitations": []}
            if not plan["run_correlation"] and not plan["run_prediction"]:
                decision, why = "recommend", why + " Nothing to analyse in parallel."
        elif state.get("reinvestigate"):
            decision = "reinvestigate"
            why = "Targeted reinvestigation: " + ", ".join(state["reinvestigate"])
        elif rec is None:
            decision, why = "recommend", "Correlation/prediction ready; generate recommendations (incidents need no forecast)."
        elif val is None:
            decision, why = "review", "Send findings to Evidence & Insight review."
        else:
            reqs = val.get("reinvestigation_requests") or []
            targets = sorted({r["target_agent"] for r in reqs if r["target_agent"] in ("correlation", "prediction") and retries.get(r["target_agent"], 0) < max_retries})
            if targets:
                upd["reinvestigate"] = targets
                upd["retries"] = {t: retries.get(t, 0) + 1 for t in targets}
                upd["recommendation"] = None
                upd["validation"] = None
                decision = "reinvestigate"
                why = f"Review flagged {len(reqs)} finding(s); re-running only: {', '.join(targets)} (attempt {max(retries.get(t, 0) for t in targets) + 1}/{max_retries})."
            else:
                decision = "finalize"
                unresolved = sum(1 for r in val["results"] if r["status"] != "verified")
                why = f"Publishing report; {unresolved} finding(s) remain unverified." if unresolved else "All findings verified; publishing report."
        upd["decision"] = decision
        upd["trace"] = [_trace("supervisor", decision, t0, why)]
        return upd

    def route(state: Day2State):
        d = state.get("decision")
        plan = state.get("plan") or {}
        if d == "dispatch":
            nodes = [n for n, k in (("correlation", "run_correlation"), ("prediction", "run_prediction")) if plan.get(k)]
            return nodes or "recommendation"
        if d == "reinvestigate":
            return list(state.get("reinvestigate") or []) or "recommendation"
        if d == "recommend":
            return "recommendation"
        if d == "review":
            return "review_findings"
        return "finalize"

    def correlation(state: Day2State) -> Dict[str, Any]:
        t0 = time.perf_counter()
        cfg = dict(state.get("config") or {})
        retry = "correlation" in (state.get("reinvestigate") or [])
        if retry:
            cfg["link_time_only"] = False
        out = run_correlation_agent(run, cfg)
        return {
            "correlation": out,
            "trace": [_trace("correlation", "reinvestigate_correlation" if retry else "correlate_events", t0,
                             f"{out.get('incident_count', 0)} incident(s) from {out.get('anomalies_considered', 0)} anomalies; links {out.get('link_strength_totals', {})}"
                             + (" (time-only links disabled)" if retry else ""),
                             group=None if retry else "dispatch-1", parent="supervisor", tools=AGENT_TOOLS["correlation"])],
        }

    def prediction(state: Day2State) -> Dict[str, Any]:
        t0 = time.perf_counter()
        retry = "prediction" in (state.get("reinvestigate") or [])
        out = run_prediction_agent(run, state.get("config") or {})
        return {
            "prediction": out,
            "trace": [_trace("prediction", "reinvestigate_prediction" if retry else "predict_risks", t0,
                             f"{len(out.get('predictions') or [])} prediction(s); {len(out.get('forecasts') or [])} forecasts "
                             f"({out.get('forecast_model_selection')}); supervised: {(out.get('supervised') or {}).get('status')}",
                             group=None if retry else "dispatch-1", parent="supervisor", tools=AGENT_TOOLS["prediction"])],
        }

    def fan_in(state: Day2State) -> Dict[str, Any]:
        t0 = time.perf_counter()
        return {"reinvestigate": [], "trace": [_trace("supervisor", "fan_in_review", t0, "Parallel branches synchronized.")]}

    def recommendation(state: Day2State) -> Dict[str, Any]:
        t0 = time.perf_counter()
        out = run_recommendation_agent(state.get("correlation") or {}, state.get("prediction") or {}, run.all_anomalies,
                                       provider=provider, use_llm=use_llm)
        return {
            "recommendation": out,
            "trace": [_trace("recommendation", "recommend_actions", t0,
                             f"{len(out['plans'])} plan(s), {len(out['recommendations'])} action(s); LLM explanations: {out['llm_explanations_used']}",
                             parent="supervisor", tools=AGENT_TOOLS["recommendation"])],
        }

    def review_findings(state: Day2State) -> Dict[str, Any]:
        t0 = time.perf_counter()
        corr, pred, rec = state.get("correlation") or {}, state.get("prediction") or {}, state.get("recommendation") or {}
        val = run_validation_agent(run, corr, pred, rec, provider=provider, use_llm=use_llm)
        status = {r["finding_id"]: r["status"] for r in val["results"]}
        for inc in corr.get("incidents") or []:
            inc["validation_status"] = status.get(inc["incident_id"], "unverified")
        for p in pred.get("predictions") or []:
            p["validation_status"] = status.get(p["prediction_id"], "unverified")
        for a in rec.get("recommendations") or []:
            a["validation_status"] = status.get(a["recommendation_id"], "unverified")
        return {
            "validation": val,
            "correlation": corr,
            "prediction": pred,
            "recommendation": rec,
            "trace": [_trace("evidence_insight_review", "validate_day2_findings", t0,
                             f"{val['status_counts']}; reinvestigation requests: {len(val['reinvestigation_requests'])}; critic used: {val['critic'].get('used')}",
                             parent="supervisor", tools=AGENT_TOOLS["evidence_insight_review"])],
        }

    def finalize(state: Day2State) -> Dict[str, Any]:
        t0 = time.perf_counter()
        path = write_day2_report(run, state, provider=provider, use_llm=use_llm, out_dir=out_dir)
        return {"summary_path": str(path), "trace": [_trace("supervisor", "finalize", t0, f"Wrote {path.name}")]}

    g = StateGraph(Day2State)
    for name, fn in (("supervisor", supervisor), ("correlation", correlation), ("prediction", prediction), ("fan_in", fan_in),
                     ("recommendation", recommendation), ("review_findings", review_findings), ("finalize", finalize)):
        g.add_node(name, fn)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", route, {"correlation": "correlation", "prediction": "prediction",
                                                  "recommendation": "recommendation", "review_findings": "review_findings", "finalize": "finalize"})
    g.add_edge("correlation", "fan_in")
    g.add_edge("prediction", "fan_in")
    g.add_edge("fan_in", "supervisor")
    g.add_edge("recommendation", "supervisor")
    g.add_edge("review_findings", "supervisor")
    g.add_edge("finalize", END)
    return g.compile()


def _executive_summary(run: Day1Run, corr: Dict[str, Any], pred: Dict[str, Any], rec: Dict[str, Any], val: Dict[str, Any]) -> str:
    incs = corr.get("incidents") or []
    preds = pred.get("predictions") or []
    plans = rec.get("plans") or []
    parts = [f"Day 2 analysed {len(run.all_anomalies)} Day 1 anomalies from {run.dataset} and formed {len(incs)} incident(s) "
             f"({corr.get('multi_service_incidents', 0)} spanning several services)."]
    if incs:
        top = incs[0]
        rc = top.get("root_cause_candidate") or {}
        parts.append(f"Top incident {top['incident_id']} ({top['severity']}, {top['correlation_confidence']} confidence) started {top['start']}; "
                     f"possible initiating event: {rc.get('title')} in {rc.get('service')}.")
    future = [p for p in preds if p["prediction_type"] != "ongoing_incident"]
    if future:
        p = future[0]
        parts.append(f"Top forward-looking risk: {p['affected_service']} — {p['predicted_issue']} ({p['risk_level']}, heuristic score {p['risk_score']}).")
    else:
        parts.append("No forward-looking risk was predicted with enough support" + (" (prediction abstained)." if pred.get("status") == "abstained" else "."))
    if plans:
        parts.append(f"{len(plans)} action plan(s); first: {plans[0]['summary']} ({plans[0]['priority']} priority).")
    if val:
        c = val.get("status_counts") or {}
        parts.append(f"Evidence review: {c.get('verified', 0)} finding(s) verified, {sum(v for k, v in c.items() if k != 'verified')} not verified.")
    return " ".join(parts)


def write_day2_report(run: Day1Run, state: Day2State, provider: Optional[BaseLLMProvider], use_llm: bool, out_dir: Path) -> Path:
    corr = state.get("correlation") or {}
    pred = state.get("prediction") or {}
    rec = state.get("recommendation") or {}
    val = state.get("validation") or {}
    exec_summary = _executive_summary(run, corr, pred, rec, val)
    mode = "deterministic"
    if use_llm and provider is not None:
        try:
            res = provider.generate_json([
                {"role": "system", "content": "Rewrite this incident-intelligence summary in 3 clear sentences for an engineering manager. "
                 "Keep every number, id and service name exactly. Do not add facts. Return JSON: {\"executive_summary\": \"...\"}"},
                {"role": "user", "content": exec_summary},
            ])
            if isinstance(res.parsed_json.get("executive_summary"), str):
                exec_summary, mode = res.parsed_json["executive_summary"][:1200], "llm"
        except Exception:
            pass
    preds = pred.get("predictions") or []
    payload: Dict[str, Any] = {
        "analysis_run_id": run.analysis_run_id,
        "dataset": run.dataset,
        "day1_run_label": run.day1_run_label,
        "as_of": run.__dict__.get("as_of"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": DAY2_SCOPE,
        "executive_summary": exec_summary,
        "executive_summary_mode": mode,
        "plan": state.get("plan"),
        "headline": {
            "day1_anomalies": len(run.all_anomalies),
            "day1_verified_anomalies": len(run.verified_anomalies),
            "incidents": corr.get("incident_count", 0),
            "multi_service_incidents": corr.get("multi_service_incidents", 0),
            "predictions": len(preds),
            "ongoing_incidents": sum(1 for p in preds if p["prediction_type"] == "ongoing_incident"),
            "forecast_breaches": sum(1 for p in preds if p["prediction_type"] == "forecast_threshold_breach"),
            "high_risk_services": sum(1 for r in pred.get("service_risk") or [] if r["risk_level"] == "high"),
            "medium_risk_services": sum(1 for r in pred.get("service_risk") or [] if r["risk_level"] == "medium"),
            "action_plans": len(rec.get("plans") or []),
            "actions": len(rec.get("recommendations") or []),
            "verified_findings": (val.get("status_counts") or {}).get("verified", 0),
            "unverified_findings": sum(v for k, v in (val.get("status_counts") or {}).items() if k != "verified"),
            "prediction_cutoff": pred.get("prediction_cutoff"),
        },
        "correlation": corr,
        "prediction": pred,
        "recommendation": rec,
        "validation": val,
        "agent_trace": state.get("trace") or [],
        "retries": state.get("retries") or {},
        "agents": ["supervisor", "correlation", "prediction", "recommendation", "evidence_insight_review", "advisor"],
        "limitations": sorted(set((corr.get("limitations") or []) + (pred.get("limitations") or []) + (rec.get("limitations") or []))),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, obj in (("incidents.json", corr), ("predictions.json", pred), ("recommendations.json", rec), ("validation.json", val)):
        (out_dir / name).write_text(json.dumps(obj, indent=2, default=str), encoding="utf-8")
    p = out_dir / "day2_summary.json"
    p.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    (out_dir / "day2_summary.md").write_text(_markdown(payload), encoding="utf-8")
    return p


def _markdown(p: Dict[str, Any]) -> str:
    h = p["headline"]
    L = [f"# LogPulse — Day 2 Incident Intelligence Report ({p['dataset']} / {p['day1_run_label']})", "", f"> {p['scope']}", ""]
    if p.get("as_of"):
        L += [f"> Replay mode: only data up to {p['as_of']} was visible.", ""]
    L += ["## Executive Summary", "", p["executive_summary"], "",
          f"- Incidents: {h['incidents']} ({h['multi_service_incidents']} multi-service)",
          f"- Predictions: {h['predictions']} (ongoing {h['ongoing_incidents']}, forecast breaches {h['forecast_breaches']}); cutoff {h['prediction_cutoff']}",
          f"- Action plans: {h['action_plans']} ({h['actions']} actions)",
          f"- Evidence review: {h['verified_findings']} verified, {h['unverified_findings']} not verified", "", "## Incidents", ""]
    for inc in (p["correlation"].get("incidents") or [])[:15]:
        rc = inc["root_cause_candidate"]
        L.append(f"### {inc['incident_id']} — {inc['title']} (`{inc['severity']}`, confidence `{inc['correlation_confidence']}`, {inc.get('validation_status')})")
        L.append(f"- Window: `{inc['start']}` → `{inc['end']}`; services: {', '.join(inc['services'])}")
        L.append(f"- Possible initiating event: {rc['title']} in `{rc['service']}` ({rc['anomaly_id']}). {rc['reason']}")
        L.append(f"- Observed relationships: {', '.join(inc.get('observed_relationships') or []) or 'none'}; inferred: {', '.join(inc.get('inferred_relationships') or []) or 'none'}")
        for a in inc.get("alternative_explanations") or []:
            L.append(f"- Alternative explanation: {a}")
        for t in inc["timeline"][:6]:
            L.append(f"  - `{t['time']}` {t['service']}: {t['title']} ({t['severity']})")
        L.append("")
    L += ["## Predictions", "", "| ID | Service | Type | Risk | Issue | Model |", "|---|---|---|---|---|---|"]
    for pr in p["prediction"].get("predictions") or []:
        L.append(f"| {pr['prediction_id']} | {pr['affected_service']} | {pr['prediction_type']} | {pr['risk_level']} ({pr['risk_score']}) | {pr['predicted_issue']} | {pr['model_used']} |")
    sup = p["prediction"].get("supervised") or {}
    L += ["", f"Supervised model: {sup.get('status')} — {sup.get('note') or sup.get('reason') or ''}", ""]
    for a in p["prediction"].get("abstentions") or []:
        L.append(f"- Abstained ({a['scope']}): {a['reason']}")
    L += ["", "## Recommended Actions", ""]
    acts = {a["recommendation_id"]: a for a in p["recommendation"].get("recommendations") or []}
    for pl in (p["recommendation"].get("plans") or [])[:12]:
        L.append(f"### {pl['rank']}. [{pl['priority']}] {pl['summary']} ({pl['kind']})")
        for aid in pl["action_ids"]:
            a = acts[aid]
            appr = " — requires human approval" if a["requires_human_approval"] else ""
            L.append(f"- **{a['action_type']}**: {a['action']}{appr}. Expected impact: {a['expected_impact']} Recovery time: unknown.")
        if pl.get("explanation_llm"):
            L.append(f"- Why: {pl['explanation_llm']}")
        L.append("")
    L += ["## Limitations", ""] + [f"- {x}" for x in p["limitations"]]
    return "\n".join(L) + "\n"


def _replay_outcomes(full: Day1Run, pred: Dict[str, Any], as_of: str) -> Dict[str, Any]:
    """After predictions are persisted: what actually happened next (from the full, unseen data)."""
    t = to_epoch(as_of) or 0
    out = []
    for p in pred.get("predictions") or []:
        horizon = max(int(p.get("forecast_horizon_minutes") or 15), 1) * 60
        later = sorted(
            to_epoch(a.get("window_start")) for a in full.all_anomalies
            if a.get("affected_service") == p["affected_service"] and (to_epoch(a.get("window_start")) or 0) > t
            and (to_epoch(a.get("window_start")) or 0) <= t + horizon
        )
        out.append({"prediction_id": p["prediction_id"], "service": p["affected_service"], "type": p["prediction_type"],
                    "followed_by_anomaly_within_horizon": bool(later), "lead_time_seconds": round(later[0] - t, 1) if later else None})
    future_types = [o for o in out if o["type"] != "ongoing_incident"]
    return {"as_of": as_of, "outcomes": out,
            "future_predictions": len(future_types), "hits": sum(1 for o in future_types if o["followed_by_anomaly_within_horizon"]),
            "note": "Outcomes computed after predictions were saved, from data hidden during prediction."}


def run_day2(
    analysis_run_id: str,
    provider: Optional[BaseLLMProvider] = None,
    use_llm: bool = True,
    config: Optional[Dict[str, Any]] = None,
    as_of: Optional[str] = None,
) -> Dict[str, Any]:
    """Run the Day 2 workflow on a finished Day 1 run. With ``as_of``, run a leakage-free replay."""
    full = load_day1_run(analysis_run_id)
    run = full.cutoff(as_of) if as_of else full
    out_dir = full.run_dir / "day2" / (f"replay_{as_of.replace(':', '-')}" if as_of else "")
    if use_llm and provider is None:
        try:
            from app.llm.providers.factory import get_llm_provider

            provider = get_llm_provider()
        except Exception:
            provider = None
    graph = build_day2_graph(run, provider, use_llm, out_dir)
    final = graph.invoke({"analysis_run_id": run.analysis_run_id, "config": dict(config or {}), "retries": {}}, {"recursion_limit": 60})
    summary = json.loads(Path(final["summary_path"]).read_text(encoding="utf-8"))
    if as_of:
        summary["replay"] = _replay_outcomes(full, summary["prediction"], as_of)
        Path(final["summary_path"]).write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary
