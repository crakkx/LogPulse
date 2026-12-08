"""Generic troubleshooting KB retrieval (with semantic embedding fallback) and causal-safe historical lookup."""
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import duckdb
import numpy as np

from app.core.config import get_settings
from app.services.event_intelligence.embeddings import _deterministic_ngram_embed, _load_sentence_transformer

KB_PATH = Path(__file__).resolve().parent / "knowledge_base.json"


@lru_cache(maxsize=1)
def load_troubleshooting_kb() -> List[Dict[str, Any]]:
    return json.loads(KB_PATH.read_text(encoding="utf-8"))


def search_troubleshooting_kb(query_text: str, top_k: int = 3) -> List[Dict[str, Any]]:
    """Retrieve matching generic troubleshooting entries using keywords + cosine similarity (no vector DB needed)."""
    entries = load_troubleshooting_kb()
    q_low = (query_text or "").lower()
    if not entries:
        return []

    texts = [
        f"{e['failure_category']} {' '.join(e['keywords'])} {' '.join(e['typical_symptoms'])}"
        for e in entries
    ]
    settings = get_settings()
    try:
        if os.environ.get("LOGPULSE_OFFLINE_EMBEDDINGS") == "1":
            raise RuntimeError("Offline embedding mode forced")
        model = _load_sentence_transformer(settings.embedding_model_name)
        vecs = np.asarray(model.encode([query_text, *texts], normalize_embeddings=True, show_progress_bar=False), dtype=np.float32)
        q_vec, kb_vecs = vecs[0], vecs[1:]
        sem_sims = np.dot(kb_vecs, q_vec).tolist()
    except Exception:
        vecs = _deterministic_ngram_embed([query_text, *texts], dim=384)
        q_vec, kb_vecs = vecs[0], vecs[1:]
        sem_sims = np.dot(kb_vecs, q_vec).tolist()

    scored: List[tuple[float, Dict[str, Any]]] = []
    for entry, sim in zip(entries, sem_sims):
        kw_hits = sum(1 for kw in entry["keywords"] if kw.lower() in q_low)
        combined = float(sim) + 0.18 * kw_hits
        scored.append((combined, {**entry, "match_score": round(combined, 4), "keyword_hits": kw_hits}))

    scored.sort(key=lambda x: -x[0])
    return [item for _, item in scored[:top_k]]


def _esc(path: Path) -> str:
    return str(path).replace("'", "''")


def inspect_historical_similar_events(
    enriched_parquet_path: Path,
    service: str,
    query_terms: List[str],
    cutoff_timestamp: Optional[str] = None,
    limit: int = 8,
) -> Dict[str, Any]:
    """Retrieve historical similar fault logs <= cutoff and inspect post-event trajectory cautiously.

    Strictly distinguishes:
    - historical_recurrence: repeated similar logs observed earlier
    - observed_recovery: subsequent logs returned to INFO/2xx after a gap
    - unknown_remediation_action: logs never establish what operator action fixed a past incident
    """
    if not enriched_parquet_path.exists():
        return {
            "similar_historical_count": 0,
            "outcome_classification": "unknown_remediation_action",
            "observed_recovery": False,
            "historical_recurrence": False,
            "notes": ["Enriched log artifact unavailable for historical outcome check."],
            "sample_log_ids": [],
        }

    con = duckdb.connect(database=":memory:")
    clauses = ["service = ?", "(level IN ('ERROR', 'CRITICAL', 'WARNING') OR COALESCE(status_code, 0) >= 500)"]
    params: List[Any] = [service]
    if cutoff_timestamp:
        clauses.append("(timestamp = '' OR timestamp <= ?)")
        params.append(cutoff_timestamp)
    cur = con.execute(
        "SELECT log_id, timestamp, level, status_code, event_template, raw_log "
        f"FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {' AND '.join(clauses)} "
        "ORDER BY timestamp ASC LIMIT 200",
        params,
    )
    rows = cur.fetchall()

    # Check if there were later healthy INFO/2xx events in the same service strictly <= cutoff
    clean_terms = [t.lower() for t in query_terms if t and len(t) >= 3]
    matched: List[Dict[str, Any]] = []
    for lid, ts, lvl, sc, tpl, raw in rows:
        txt = f"{tpl or ''} {raw or ''}".lower()
        if not clean_terms or any(t in txt for t in clean_terms):
            matched.append({"log_id": str(lid), "timestamp": str(ts or ""), "level": str(lvl or "")})

    observed_recovery = False
    if matched and matched[0]["timestamp"]:
        later_clauses = ["service = ?", "timestamp > ?", "level = 'INFO'", "COALESCE(status_code, 200) < 400"]
        later_params: List[Any] = [service, matched[0]["timestamp"]]
        if cutoff_timestamp:
            later_clauses.append("timestamp <= ?")
            later_params.append(cutoff_timestamp)
        later_ok = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {' AND '.join(later_clauses)}",
            later_params,
        ).fetchone()[0]
        observed_recovery = int(later_ok or 0) > 0
    con.close()

    recurrence = len(matched) >= 2
    notes = [
        "Observed remediation action causing any past recovery is unknown from log records alone (logs show symptoms, not external operator commands)."
    ]
    if recurrence:
        outcome = "historical_recurrence"
        notes.append(f"Pattern recurred {len(matched)} time(s) in {service} prior to cutoff.")
    elif observed_recovery:
        outcome = "observed_recovery"
        notes.append("Subsequent INFO/healthy records occurred later in logs, though remediation cause remains unknown.")
    else:
        outcome = "unknown_remediation_action"

    return {
        "similar_historical_count": len(matched),
        "outcome_classification": outcome,
        "observed_recovery": observed_recovery,
        "historical_recurrence": recurrence,
        "notes": notes,
        "sample_log_ids": [m["log_id"] for m in matched[:limit]],
    }
