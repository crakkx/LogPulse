"""Streaming CSV exporters for Canonical (28-column) and Extended (flattened dynamic attributes) CSVs."""
import csv
import io
import json
from pathlib import Path
from typing import Iterator, List

from app.core.constants import CANONICAL_FIELDS


def collect_dynamic_attribute_keys(csv_path: Path, extra_declared_keys: List[str] | None = None) -> List[str]:
    """Scan CSV attributes column to discover dynamic flattened columns in deterministic sorted order."""
    keys: set[str] = set(extra_declared_keys or [])
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw_attrs = row.get("attributes")
            if not raw_attrs or raw_attrs == "{}":
                continue
            try:
                obj = json.loads(raw_attrs)
                if isinstance(obj, dict):
                    keys.update(str(k) for k in obj.keys())
            except (ValueError, TypeError):
                continue
    return sorted(keys)


def stream_extended_csv(
    csv_path: Path,
    declared_dynamic_keys: List[str] | None = None,
) -> Iterator[bytes]:
    """Stream canonical 28 columns plus flattened dynamic attributes without loading whole CSV into RAM."""
    dyn_keys = collect_dynamic_attribute_keys(csv_path, declared_dynamic_keys)
    canonical_set = set(CANONICAL_FIELDS)
    col_mapping = [
        (k, f"attr_{k}" if k in canonical_set else k)
        for k in dyn_keys
    ]
    out_fieldnames = list(CANONICAL_FIELDS) + [out_name for _, out_name in col_mapping]

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=out_fieldnames)
    writer.writeheader()
    yield buf.getvalue().encode("utf-8")
    buf.seek(0)
    buf.truncate(0)

    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader, 1):
            out_row = {col: row.get(col, "") for col in CANONICAL_FIELDS}
            try:
                attrs = json.loads(row.get("attributes") or "{}")
                if not isinstance(attrs, dict):
                    attrs = {}
            except (ValueError, TypeError):
                attrs = {}
            for orig_k, out_col in col_mapping:
                val = attrs.get(orig_k)
                if isinstance(val, (dict, list)):
                    out_row[out_col] = json.dumps(val, separators=(",", ":"), ensure_ascii=False)
                elif val is None:
                    out_row[out_col] = ""
                else:
                    out_row[out_col] = val
            writer.writerow(out_row)
            if idx % 200 == 0:
                yield buf.getvalue().encode("utf-8")
                buf.seek(0)
                buf.truncate(0)

    rem = buf.getvalue()
    if rem:
        yield rem.encode("utf-8")
