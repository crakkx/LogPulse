"""Drain3 event template mining with chronological baseline isolation and Parquet export."""
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pyarrow as pa
import pyarrow.parquet as pq
from drain3 import TemplateMiner
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

# Pre-masking for structured tokens not caught by default Drain3 rules while keeping status codes intact
HTTP_STATUS_PRESERVE_RE = re.compile(r'status:\s*(\d{3})')


def _build_drain3_miner() -> TemplateMiner:
    cfg = TemplateMinerConfig()
    cfg.drain_sim_th = 0.70
    cfg.drain_depth = 4
    cfg.drain_max_children = 100
    cfg.drain_max_clusters = 2000
    cfg.masking_instructions = [
        MaskingInstruction(r"\breq-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", "<REQ_ID>"),
        MaskingInstruction(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", "<UUID>"),
        MaskingInstruction(r"\bblk_-?\d+\b", "<BLK>"),
        MaskingInstruction(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\d.])", "<IP>"),
        MaskingInstruction(r"\b0x[0-9a-fA-F]+\b", "<HEX>"),
        MaskingInstruction(r"\b[0-9a-fA-F]{16,}\b", "<HEX>"),
        MaskingInstruction(r"/(?:var|mnt|tmp|home|opt|etc|usr)/[^\s\"'\)]+", "<PATH>"),
        MaskingInstruction(r"(?<![A-Za-z0-9_=-])-?\d+(?:\.\d+)?(?![A-Za-z0-9_])", "<NUM>"),
    ]
    return TemplateMiner(config=cfg)


def prepare_message_for_drain3(row: Dict[str, Any]) -> str:
    """Normalize HTTP or log messages while preserving status codes and key operation names."""
    if row.get("http_method") and row.get("http_path"):
        status = row.get("status_code") or "?"
        # Mask UUID/hex/numbers in URL path while preserving method and exact HTTP status code
        path = str(row["http_path"])
        path = re.sub(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", "<UUID>", path)
        path = re.sub(r"\b[0-9a-fA-F]{16,}\b", "<HEX>", path)
        path = re.sub(r"\b\d+\b", "<NUM>", path)
        base_http = f"HTTP {row['http_method']} {path} status={status}"
        msg = str(row.get("message") or "").strip()
        # Preserve trailing non-HTTP application message text when present (e.g. error reason)
        if msg and f"{row['http_method']} {row['http_path']}" not in msg:
            return f"{base_http} | {msg[:200]}"
        return base_http
    msg = str(row.get("message") or row.get("raw_log") or "")
    # Collapse multiline stack traces onto first summary line + exception type for clean template clustering
    lines = [ln.strip() for ln in msg.splitlines() if ln.strip()]
    if len(lines) > 1:
        exc_line = next(
            (ln for ln in reversed(lines) if re.match(r"^[A-Za-z0-9_.$]*(?:Error|Exception|Throwable)\b", ln)),
            lines[1],
        )
        return f"{lines[0]} | {exc_line[:160]}"
    return (lines[0] if lines else "")[:500]


def mine_templates_chronological(
    csv_path: Path,
    enriched_parquet_path: Path,
    templates_json_path: Path,
    reference_fraction: float = 0.5,
    known_reference_templates: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Mine event templates using Drain3 with strict chronological baseline isolation.

    Records are scanned in file order; the first `reference_fraction` acts as reference history
    (unless `known_reference_templates` is supplied from a separate healthy baseline run).
    Templates first encountered in the evaluation portion are flagged `template_novelty=True`.
    """
    rows: List[Dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(r)

    total = len(rows)
    split_idx = max(1, int(total * reference_fraction)) if known_reference_templates is None and total >= 6 else total

    miner = _build_drain3_miner()
    cluster_to_event_id: Dict[int, str] = {}
    template_to_event_id: Dict[str, str] = {}
    next_id_num = 1

    reference_templates: Set[str] = set(known_reference_templates or set())
    template_stats: Dict[str, Dict[str, Any]] = {}
    enriched_records: List[Dict[str, Any]] = []

    for idx, row in enumerate(rows):
        in_reference = (idx < split_idx) if known_reference_templates is None else False
        clean_msg = prepare_message_for_drain3(row)
        res = miner.add_log_message(clean_msg)
        tpl = res.get("template_mined") or clean_msg
        cid = int(res.get("cluster_id") or 0)

        if tpl in template_to_event_id:
            event_id = template_to_event_id[tpl]
        elif cid in cluster_to_event_id:
            # Cluster refined slightly -> keep stable cluster event_id
            event_id = cluster_to_event_id[cid]
            template_to_event_id[tpl] = event_id
        else:
            event_id = f"EVT-{next_id_num:04d}"
            next_id_num += 1
            cluster_to_event_id[cid] = event_id
            template_to_event_id[tpl] = event_id

        if in_reference:
            reference_templates.add(tpl)
            novelty = False
        else:
            novelty = tpl not in reference_templates

        if event_id not in template_stats:
            template_stats[event_id] = {
                "event_id": event_id,
                "cluster_id": cid,
                "template_text": tpl,
                "count": 0,
                "reference_count": 0,
                "eval_count": 0,
                "is_novel": novelty,
                "services": Counter(),
                "components": Counter(),
                "levels": Counter(),
                "sample_log_ids": [],
                "sample_messages": [],
                "first_timestamp": row.get("timestamp") or None,
                "last_timestamp": row.get("timestamp") or None,
            }

        st = template_stats[event_id]
        st["count"] += 1
        if in_reference:
            st["reference_count"] += 1
            st["is_novel"] = False
        else:
            st["eval_count"] += 1
        st["services"][row.get("service") or "(unknown)"] += 1
        st["components"][row.get("component") or "(unknown)"] += 1
        st["levels"][row.get("level") or "UNKNOWN"] += 1
        ts = row.get("timestamp") or None
        if ts:
            if not st["first_timestamp"] or ts < st["first_timestamp"]:
                st["first_timestamp"] = ts
            if not st["last_timestamp"] or ts > st["last_timestamp"]:
                st["last_timestamp"] = ts
        if len(st["sample_log_ids"]) < 5:
            st["sample_log_ids"].append(row.get("log_id"))
            st["sample_messages"].append(str(row.get("raw_log") or "")[:300])

        enriched_records.append(
            {
                "log_id": str(row.get("log_id") or ""),
                "dataset": str(row.get("dataset") or ""),
                "run_id": str(row.get("run_id") or ""),
                "source_file": str(row.get("source_file") or ""),
                "line_number": int(row["line_number"]) if str(row.get("line_number") or "").isdigit() else 0,
                "timestamp": str(row.get("timestamp") or ""),
                "service": str(row.get("service") or "(unknown)"),
                "component": str(row.get("component") or "(unknown)"),
                "level": str(row.get("level") or "UNKNOWN"),
                "http_method": str(row.get("http_method") or ""),
                "status_code": int(row["status_code"]) if str(row.get("status_code") or "").isdigit() else None,
                "latency_ms": float(row["latency_ms"]) if row.get("latency_ms") not in (None, "") else None,
                "operation_duration_ms": float(row["operation_duration_ms"]) if row.get("operation_duration_ms") not in (None, "") else None,
                "request_id": str(row.get("request_id") or ""),
                "resource_ids": str(row.get("resource_ids") or "[]"),
                "attributes": str(row.get("attributes") or "{}"),
                "event_id": event_id,
                "event_template": tpl,
                "event_category": "unclassified",
                "event_type": "unknown",
                "semantic_risk": "low",
                "template_novelty": bool(novelty),
                "in_reference_split": bool(in_reference),
                "raw_log": str(row.get("raw_log") or ""),
            }
        )

    # Serialize template summary
    templates_list: List[Dict[str, Any]] = []
    for eid, st in sorted(template_stats.items(), key=lambda kv: -kv[1]["count"]):
        templates_list.append(
            {
                "event_id": eid,
                "template_text": st["template_text"],
                "count": st["count"],
                "reference_count": st["reference_count"],
                "eval_count": st["eval_count"],
                "is_novel": st["is_novel"],
                "services": dict(st["services"]),
                "components": dict(st["components"]),
                "levels": dict(st["levels"]),
                "sample_log_ids": st["sample_log_ids"],
                "sample_messages": st["sample_messages"],
                "first_timestamp": st["first_timestamp"],
                "last_timestamp": st["last_timestamp"],
            }
        )

    templates_json_path.parent.mkdir(parents=True, exist_ok=True)
    templates_json_path.write_text(
        json.dumps(
            {
                "total_records": total,
                "reference_split_index": split_idx,
                "unique_templates": len(templates_list),
                "novel_templates": sum(1 for t in templates_list if t["is_novel"]),
                "templates": templates_list,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Write initial enriched Parquet artifact
    _write_enriched_parquet(enriched_records, enriched_parquet_path)

    return {
        "total_records": total,
        "reference_split_index": split_idx,
        "unique_templates": len(templates_list),
        "novel_templates": sum(1 for t in templates_list if t["is_novel"]),
        "templates": templates_list,
        "enriched_records": enriched_records,
    }


def _write_enriched_parquet(records: List[Dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    schema = pa.schema(
        [
            ("log_id", pa.string()),
            ("dataset", pa.string()),
            ("run_id", pa.string()),
            ("source_file", pa.string()),
            ("line_number", pa.int64()),
            ("timestamp", pa.string()),
            ("service", pa.string()),
            ("component", pa.string()),
            ("level", pa.string()),
            ("http_method", pa.string()),
            ("status_code", pa.int64()),
            ("latency_ms", pa.float64()),
            ("operation_duration_ms", pa.float64()),
            ("request_id", pa.string()),
            ("resource_ids", pa.string()),
            ("attributes", pa.string()),
            ("event_id", pa.string()),
            ("event_template", pa.string()),
            ("event_category", pa.string()),
            ("event_type", pa.string()),
            ("semantic_risk", pa.string()),
            ("template_novelty", pa.bool_()),
            ("in_reference_split", pa.bool_()),
            ("raw_log", pa.string()),
        ]
    )
    if not records:
        table = pa.Table.from_pylist([], schema=schema)
    else:
        table = pa.Table.from_pylist(records, schema=schema)
    pq.write_table(table, path)


def update_enriched_parquet_classifications(
    enriched_parquet_path: Path,
    classifications_by_event_id: Dict[str, Dict[str, Any]],
) -> None:
    """Stamp LLM/cached event_category, event_type, and semantic_risk into enriched_logs.parquet."""
    if not enriched_parquet_path.exists():
        return
    table = pq.read_table(enriched_parquet_path)
    records = table.to_pylist()
    for rec in records:
        cls = classifications_by_event_id.get(rec["event_id"])
        if cls:
            rec["event_category"] = cls.get("category", "unclassified")
            rec["event_type"] = cls.get("event_type", "unknown")
            rec["semantic_risk"] = cls.get("semantic_risk", "low")
    _write_enriched_parquet(records, enriched_parquet_path)
