"""Generic declarative log extraction engine with bounded regex execution and multiline support."""
import csv
import json
import os
import re as std_re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

import regex

from app.core.constants import (
    ALLOWED_CANONICAL_LEVELS,
    CANONICAL_FIELDS,
    CANONICAL_FIELD_SET,
    LEVELS,
)
from app.parsers.builtin.legacy_extractors import apply_builtin_postprocess, compute_log_id
from app.parsers.safe_regex import (
    RegexExecutionTimeoutError,
    UnsafeRegexError,
    compile_safe_regex,
    safe_findall,
    safe_fullmatch,
    safe_search,
)
from app.schemas.parser_config import DynamicFieldProposal, ParserConfig, SecondaryPatternRule

TRACEBACK_START_RE = std_re.compile(
    r"^(?:\s+|Traceback \(most recent call last\):|Caused by:|Suppressed:|"
    r"During handling of the above exception|at\s+[A-Za-z0-9_.$]+\(|"
    r'File\s+"|\.\.\.\s+\d+\s+more\b|'
    r"[A-Za-z0-9_.$]*(?:Error|Exception|Throwable)(?::|\s|$))"
)
COMMON_TIMESTAMP_PREFIX_RE = std_re.compile(
    r"^(?:\d{4}[-./]\d{2}[-./]\d{2}|\d{6}\s+\d{6}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}|"
    r"<\d{1,3}>\d+\s+\d{4}-\d{2}-\d{2}|-\s+\d{9,}|\S+\s+\d{4}-\d{2}-\d{2})"
)
MAX_MULTILINE_LINES = 80
MAX_MULTILINE_BYTES = 65536


class RecordParseError(ValueError):
    """Raised when a log record cannot be matched or fails strict extraction rules."""


def _parse_bool(val: Any) -> Optional[bool]:
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "y"):
        return True
    if s in ("false", "0", "no", "n"):
        return False
    return None


def coerce_value(value: Any, data_type: str, strict: bool = False) -> Any:
    """Safely convert a value into the declared schema data type without fabricating values."""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if value in ("", "-", "null", "None", "N/A"):
            return None
    try:
        if data_type == "integer":
            if isinstance(value, bool):
                raise ValueError("Boolean cannot be cast to integer")
            return int(float(value)) if isinstance(value, str) and "." in value and float(value).is_integer() else int(value)
        if data_type == "float":
            out = float(value)
            if out != out or out in (float("inf"), float("-inf")):
                raise ValueError("Non-finite float")
            return out
        if data_type == "boolean":
            parsed = _parse_bool(value)
            if parsed is None:
                raise ValueError(f"Invalid boolean: {value}")
            return parsed
        if data_type == "timestamp":
            dt = parse_timestamp_value(str(value), ["ISO8601"])
            return dt.isoformat() if dt else None
        return str(value)
    except (ValueError, TypeError) as exc:
        if strict:
            raise RecordParseError(f"Failed converting '{value}' to {data_type}: {exc}") from exc
        return None


def apply_whitelisted_transform(value: Any, transform: str, strict: bool = False) -> Any:
    """Execute only whitelisted declarative transforms (zero eval/code execution)."""
    if value is None or transform in ("none", ""):
        return value
    s = str(value).strip()
    if s in ("", "-"):
        return None
    try:
        if transform == "strip":
            return s
        if transform == "lowercase":
            return s.lower()
        if transform == "uppercase":
            return s.upper()
        if transform == "int":
            return int(s)
        if transform == "float":
            return float(s)
        if transform == "bool":
            return _parse_bool(s)
        if transform == "string":
            return s
        if transform == "seconds_to_ms":
            return round(float(s) * 1000.0, 6)
        if transform == "microseconds_to_ms":
            return round(float(s) / 1000.0, 6)
        if transform == "nanoseconds_to_ms":
            return round(float(s) / 1_000_000.0, 6)
        if transform == "kb_to_bytes":
            return int(round(float(s) * 1024.0))
        if transform == "mb_to_bytes":
            return int(round(float(s) * 1024.0 * 1024.0))
        if transform == "split_first_dot":
            return s.split(".")[0]
        if transform == "split_first_colon":
            return s.split(":")[0]
        if transform == "split_dollar_first":
            return s.split("$")[0]
        if transform == "iso_timestamp":
            dt = parse_timestamp_value(s, ["ISO8601"])
            return dt.isoformat() if dt else None
    except (ValueError, TypeError) as exc:
        if strict:
            raise RecordParseError(f"Transform '{transform}' failed on '{s}': {exc}") from exc
        return None
    return value


def parse_timestamp_value(raw_ts: str, formats: List[str]) -> Optional[datetime]:
    """Parse raw timestamp text into a datetime object using configured formats or ISO8601."""
    if not raw_ts or not str(raw_ts).strip():
        return None
    s = str(raw_ts).strip()
    # Normalize comma milliseconds like 2026-01-15 10:00:01,123
    s_iso_candidate = s.replace(",", ".")

    candidates = list(formats or [])
    if "ISO8601" not in candidates:
        candidates.append("ISO8601")

    for fmt in candidates:
        try:
            if fmt == "ISO8601":
                iso_str = s_iso_candidate[:-1] + "+00:00" if s_iso_candidate.endswith("Z") else s_iso_candidate
                return datetime.fromisoformat(iso_str)
            if fmt == "EPOCH_SECONDS":
                return datetime.fromtimestamp(float(s), tz=timezone.utc)
            if fmt == "EPOCH_MILLIS":
                return datetime.fromtimestamp(float(s) / 1000.0, tz=timezone.utc)
            return datetime.strptime(s, fmt)
        except (ValueError, OverflowError, OSError):
            continue
    return None


def extract_json_path(obj: Dict[str, Any], path: str) -> Any:
    """Safely navigate dot-separated JSON path (optional leading '$.')."""
    if not path:
        return None
    clean = path.strip()
    if clean.startswith("$."):
        clean = clean[2:]
    elif clean.startswith("$"):
        clean = clean[1:]
    curr: Any = obj
    for part in clean.split("."):
        if isinstance(curr, dict) and part in curr:
            curr = curr[part]
        else:
            return None
    return curr


class CompiledParser:
    """Compiled runtime representation of a declarative ParserConfig."""

    def __init__(self, config: ParserConfig):
        self.config = config
        self.header_regexes: List[regex.Pattern] = []
        self.continuation_regex: Optional[regex.Pattern] = None
        self.secondary_compiled: List[Tuple[SecondaryPatternRule, regex.Pattern]] = []
        self.dynamic_compiled: List[Tuple[DynamicFieldProposal, Optional[regex.Pattern]]] = []
        self.severity_map: Dict[str, str] = {**LEVELS}
        for k, v in config.severity_mapping.items():
            upper_v = v.upper()
            self.severity_map[k.upper()] = upper_v if upper_v in ALLOWED_CANONICAL_LEVELS else "UNKNOWN"

        if config.parser_type in ("regex", "builtin"):
            assert config.header_pattern is not None
            self.header_regexes.append(compile_safe_regex(config.header_pattern))
            for alt in config.alternative_header_patterns:
                self.header_regexes.append(compile_safe_regex(alt))

        if config.continuation_pattern:
            self.continuation_regex = compile_safe_regex(config.continuation_pattern, allow_catchall=True)

        for rule in config.secondary_patterns:
            compiled_sec = compile_safe_regex(rule.pattern, allow_catchall=True)
            self.secondary_compiled.append((rule, compiled_sec))

        for dyn in config.new_fields:
            compiled_dyn = compile_safe_regex(dyn.pattern, allow_catchall=True) if dyn.pattern else None
            self.dynamic_compiled.append((dyn, compiled_dyn))

    def matches_header(self, line: str) -> bool:
        """Check whether a single line starts/matches a primary record header."""
        if self.config.parser_type == "json":
            stripped = line.lstrip()
            if not stripped.startswith("{"):
                return False
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    return False
                return all(k in obj for k in self.config.json_required_keys)
            except (ValueError, TypeError):
                return False

        for pat in self.header_regexes:
            try:
                if safe_fullmatch(pat, line) is not None:
                    return True
            except RegexExecutionTimeoutError:
                return False
        return False

    def is_continuation_line(self, line: str) -> bool:
        """Determine whether a non-header line should be appended to a preceding multiline record."""
        strategy = self.config.multiline_strategy
        if strategy == "single_line":
            return False
        if strategy == "regex_continuation" and self.continuation_regex is not None:
            return safe_search(self.continuation_regex, line) is not None
        if strategy == "indent_or_traceback":
            return bool(TRACEBACK_START_RE.match(line))
        if strategy == "timestamp_anchored":
            return not bool(COMMON_TIMESTAMP_PREFIX_RE.match(line))
        return False

    def parse_record(
        self,
        raw: str,
        run_id: str,
        source_file: str,
        line_number: int,
        strict_types: bool = False,
    ) -> Dict[str, Any]:
        """Parse one complete single-line or assembled multiline raw record into canonical fields."""
        cfg = self.config
        if cfg.parser_type == "builtin" and cfg.builtin_handler in ("openstack", "hdfs", "bgl"):
            # Single-line exact parity with scripts/logpulse_parse.py
            first_line, _, rest = raw.partition("\n")
            m = safe_fullmatch(self.header_regexes[0], first_line)
            if not m:
                raise RecordParseError("Unrecognized header")
            groups = m.groupdict()
            if rest:
                groups["message"] = (groups.get("message") or "") + "\n" + rest
            row = apply_builtin_postprocess(
                cfg.builtin_handler, groups, raw, run_id, source_file, line_number
            )
            return row

        if cfg.parser_type == "json":
            return self._parse_json_record(raw, run_id, source_file, line_number, strict_types)

        return self._parse_regex_record(raw, run_id, source_file, line_number, strict_types)

    def _parse_regex_record(
        self,
        raw: str,
        run_id: str,
        source_file: str,
        line_number: int,
        strict_types: bool,
    ) -> Dict[str, Any]:
        cfg = self.config
        first_line, _, continuation = raw.partition("\n")
        match = None
        for pat in self.header_regexes:
            match = safe_fullmatch(pat, first_line)
            if match is not None:
                break
        if match is None:
            raise RecordParseError("Unrecognized header")

        groups = {k: v for k, v in match.groupdict().items()}
        if continuation:
            groups["message"] = ((groups.get("message") or "") + "\n" + continuation).strip("\n")

        row: Dict[str, Any] = dict.fromkeys(CANONICAL_FIELDS)
        attrs: Dict[str, Any] = {}
        resource_ids: List[str] = []

        row["log_id"] = compute_log_id(cfg.format_name, run_id, source_file, line_number)
        row["dataset"] = cfg.format_name
        row["run_id"] = run_id
        row["source_file"] = source_file
        row["line_number"] = line_number
        row["raw_log"] = raw

        # Apply explicit field mappings first, plus implicit same-name canonical mappings
        mapped_sources = set()
        for src_key, target_key in cfg.field_mappings.items():
            if src_key in groups and groups[src_key] is not None:
                val = groups[src_key]
                mapped_sources.add(src_key)
                if target_key in cfg.field_transforms:
                    val = apply_whitelisted_transform(val, cfg.field_transforms[target_key], strict=strict_types)
                if target_key in CANONICAL_FIELD_SET:
                    row[target_key] = val
                else:
                    attrs[target_key] = val

        for src_key, val in groups.items():
            if val is None or src_key in mapped_sources:
                continue
            if src_key in CANONICAL_FIELD_SET and row.get(src_key) is None:
                if src_key in cfg.field_transforms:
                    val = apply_whitelisted_transform(val, cfg.field_transforms[src_key], strict=strict_types)
                row[src_key] = val

        # Normalize timestamps
        self._populate_timestamps(row, groups)

        # Normalize severity
        raw_level = row.get("level_raw") or groups.get("level") or row.get("level")
        if raw_level is not None:
            raw_level_str = str(raw_level).strip()
            row["level_raw"] = raw_level_str
            row["level"] = self.severity_map.get(raw_level_str.upper(), "UNKNOWN")
        else:
            row["level"] = "UNKNOWN"

        # Ensure message exists
        if row.get("message") is None:
            row["message"] = groups.get("message") or first_line

        # Apply secondary patterns
        self._apply_secondary_and_dynamic(row, groups, attrs, resource_ids, strict_types)

        # Normalize canonical typed fields
        self._finalize_canonical_types(row, attrs, resource_ids, strict_types)
        return row

    def _parse_json_record(
        self,
        raw: str,
        run_id: str,
        source_file: str,
        line_number: int,
        strict_types: bool,
    ) -> Dict[str, Any]:
        cfg = self.config
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise RecordParseError(f"Invalid JSON log record: {exc}") from exc
        if not isinstance(obj, dict):
            raise RecordParseError("JSON log line must be a JSON object")
        for req_key in cfg.json_required_keys:
            if req_key not in obj:
                raise RecordParseError(f"Missing required JSON key '{req_key}'")

        row: Dict[str, Any] = dict.fromkeys(CANONICAL_FIELDS)
        attrs: Dict[str, Any] = {}
        resource_ids: List[str] = []

        row["log_id"] = compute_log_id(cfg.format_name, run_id, source_file, line_number)
        row["dataset"] = cfg.format_name
        row["run_id"] = run_id
        row["source_file"] = source_file
        row["line_number"] = line_number
        row["raw_log"] = raw

        for src_path, target_key in cfg.field_mappings.items():
            val = extract_json_path(obj, src_path)
            if val is None:
                continue
            if target_key in cfg.field_transforms:
                val = apply_whitelisted_transform(val, cfg.field_transforms[target_key], strict=strict_types)
            if target_key in CANONICAL_FIELD_SET:
                row[target_key] = val
            else:
                attrs[target_key] = val

        # Populate timestamps from mapped timestamp / epoch fields
        self._populate_timestamps(row, obj)

        # Normalize severity
        raw_level = row.get("level_raw") or row.get("level")
        if raw_level is not None:
            raw_level_str = str(raw_level).strip()
            row["level_raw"] = raw_level_str
            row["level"] = self.severity_map.get(raw_level_str.upper(), "UNKNOWN")
        else:
            row["level"] = "UNKNOWN"

        if row.get("message") is None:
            # Fallback to common JSON message keys only if explicitly mapped or present
            for fallback_k in ("message", "msg", "log"):
                if fallback_k in obj and obj[fallback_k] is not None:
                    row["message"] = str(obj[fallback_k])
                    break
        if row.get("message") is None:
            row["message"] = raw

        self._apply_secondary_and_dynamic(row, obj, attrs, resource_ids, strict_types)
        self._finalize_canonical_types(row, attrs, resource_ids, strict_types)
        return row

    def _populate_timestamps(self, row: Dict[str, Any], source_dict: Dict[str, Any]) -> None:
        cfg = self.config
        raw_ts = row.get("timestamp")
        if not raw_ts and cfg.timestamp_field in source_dict:
            raw_ts = source_dict.get(cfg.timestamp_field)
        if not raw_ts and "date" in source_dict and "time" in source_dict:
            raw_ts = f"{source_dict['date']} {source_dict['time']}"

        if raw_ts is not None:
            dt = parse_timestamp_value(str(raw_ts), cfg.timestamp_formats)
            if dt is not None:
                row["timestamp"] = dt.isoformat()
                if dt.tzinfo is not None:
                    row["timestamp_utc"] = dt.astimezone(timezone.utc).isoformat()
                    if row.get("epoch_seconds") is None:
                        row["epoch_seconds"] = int(dt.timestamp())
            else:
                # Preserve invalid raw timestamp marker only if nothing parsed; validator checks ISO validity
                row["timestamp"] = None

        if cfg.timestamp_utc_field and cfg.timestamp_utc_field in source_dict:
            utc_dt = parse_timestamp_value(
                str(source_dict[cfg.timestamp_utc_field]), cfg.timestamp_formats or ["ISO8601"]
            )
            if utc_dt is not None:
                if utc_dt.tzinfo is None:
                    utc_dt = utc_dt.replace(tzinfo=timezone.utc)
                row["timestamp_utc"] = utc_dt.astimezone(timezone.utc).isoformat()

        epoch_key = cfg.epoch_field or ("epoch_seconds" if "epoch_seconds" in source_dict else None)
        if epoch_key and source_dict.get(epoch_key) is not None:
            try:
                epoch_val = int(float(source_dict[epoch_key]))
                row["epoch_seconds"] = epoch_val
                if not row.get("timestamp_utc"):
                    row["timestamp_utc"] = datetime.fromtimestamp(epoch_val, tz=timezone.utc).isoformat()
                if not row.get("timestamp"):
                    row["timestamp"] = row["timestamp_utc"]
            except (ValueError, TypeError, OverflowError):
                pass

    def _apply_secondary_and_dynamic(
        self,
        row: Dict[str, Any],
        source_dict: Dict[str, Any],
        attrs: Dict[str, Any],
        resource_ids: List[str],
        strict_types: bool,
    ) -> None:
        for rule, compiled in self.secondary_compiled:
            text_val = row.get(rule.source_field)
            if text_val is None:
                text_val = source_dict.get(rule.source_field)
            if text_val is None:
                continue
            text = str(text_val)
            if rule.is_resource_id or rule.transform == "regex_extract_all_list":
                matches = safe_findall(compiled, text)
                for item in matches:
                    s_item = item[0] if isinstance(item, tuple) else str(item)
                    if s_item and s_item not in resource_ids:
                        resource_ids.append(s_item)
                continue
            m = safe_search(compiled, text)
            if not m:
                continue
            gdict = m.groupdict()
            if gdict:
                for g_name, g_val in gdict.items():
                    if g_val is None:
                        continue
                    target = self.config.field_mappings.get(g_name, g_name)
                    if target == rule.target_field:
                        val = apply_whitelisted_transform(g_val, rule.transform, strict=strict_types)
                        if rule.transform in ("none", "strip"):
                            val = coerce_value(val, rule.data_type, strict=strict_types)
                    elif target in self.config.field_transforms:
                        val = apply_whitelisted_transform(
                            g_val, self.config.field_transforms[target], strict=strict_types
                        )
                    else:
                        val = g_val
                    if target in CANONICAL_FIELD_SET:
                        if row.get(target) is None:
                            row[target] = val
                    else:
                        attrs[target] = val
            else:
                extracted = m.group(1) if m.groups() else m.group(0)
                val = apply_whitelisted_transform(extracted, rule.transform, strict=strict_types)
                if rule.transform in ("none", "strip"):
                    val = coerce_value(val, rule.data_type, strict=strict_types)
                if rule.target_field in CANONICAL_FIELD_SET:
                    if row.get(rule.target_field) is None:
                        row[rule.target_field] = val
                elif val is not None:
                    attrs[rule.target_field] = val

        for dyn, compiled in self.dynamic_compiled:
            if dyn.json_path and self.config.parser_type == "json":
                raw_val = extract_json_path(source_dict, dyn.json_path)
                if raw_val is not None:
                    typed_val = coerce_value(raw_val, dyn.data_type, strict=strict_types)
                    if typed_val is not None:
                        attrs[dyn.name] = typed_val
                continue
            if compiled is not None:
                text_val = row.get(dyn.source_field)
                if text_val is None:
                    text_val = source_dict.get(dyn.source_field)
                if text_val is None:
                    continue
                m = safe_search(compiled, str(text_val))
                if not m:
                    continue
                gdict = m.groupdict()
                raw_val = gdict.get(dyn.name) if dyn.name in gdict else (m.group(1) if m.groups() else m.group(0))
                if raw_val is not None:
                    typed_val = coerce_value(raw_val, dyn.data_type, strict=strict_types)
                    if typed_val is not None:
                        attrs[dyn.name] = typed_val

    def _finalize_canonical_types(
        self,
        row: Dict[str, Any],
        attrs: Dict[str, Any],
        resource_ids: List[str],
        strict_types: bool,
    ) -> None:
        for int_field in ("status_code", "response_bytes", "epoch_seconds", "ground_truth"):
            if row.get(int_field) is not None:
                row[int_field] = coerce_value(row[int_field], "integer", strict=strict_types)
        for float_field in ("latency_ms", "operation_duration_ms"):
            if row.get(float_field) is not None:
                row[float_field] = coerce_value(row[float_field], "float", strict=strict_types)

        if isinstance(row.get("resource_ids"), list):
            for item in row["resource_ids"]:
                if item not in resource_ids:
                    resource_ids.append(str(item))
        elif isinstance(row.get("resource_ids"), str) and row["resource_ids"].strip():
            try:
                parsed_ids = json.loads(row["resource_ids"])
                if isinstance(parsed_ids, list):
                    for item in parsed_ids:
                        if str(item) not in resource_ids:
                            resource_ids.append(str(item))
            except (ValueError, TypeError):
                resource_ids.append(row["resource_ids"])

        if isinstance(row.get("attributes"), dict):
            merged = dict(row["attributes"])
            merged.update(attrs)
            attrs = merged

        # Clean empty strings on nullable canonical fields
        for k in ("origin_log", "service", "component", "host", "execution_id", "request_id", "http_method", "http_path", "label_code"):
            if isinstance(row.get(k), str) and row[k].strip() in ("", "-"):
                row[k] = None

        row["resource_ids"] = json.dumps(list(dict.fromkeys(resource_ids)), separators=(",", ":"))
        row["attributes"] = json.dumps(attrs, separators=(",", ":"), ensure_ascii=False)


def iter_logical_records(
    stream: Iterable[str],
    compiled_parsers: List[CompiledParser],
) -> Iterator[Tuple[int, str]]:
    """Stream physical lines and assemble multiline records without loading file into memory."""
    pending_lines: List[str] = []
    pending_start_line: int = 0
    pending_bytes: int = 0
    uses_multiline = any(p.config.multiline_strategy != "single_line" for p in compiled_parsers)

    for line_no, raw_line in enumerate(stream, 1):
        clean = raw_line.rstrip("\r\n")
        if not uses_multiline:
            yield line_no, clean
            continue

        if not pending_lines:
            pending_lines = [clean]
            pending_start_line = line_no
            pending_bytes = len(clean)
            continue

        is_new_header = any(p.matches_header(clean) for p in compiled_parsers)
        if not is_new_header and clean.strip():
            is_cont = (
                len(pending_lines) < MAX_MULTILINE_LINES
                and pending_bytes + len(clean) < MAX_MULTILINE_BYTES
                and any(p.is_continuation_line(clean) for p in compiled_parsers)
            )
            if is_cont:
                pending_lines.append(clean)
                pending_bytes += len(clean) + 1
                continue

        yield pending_start_line, "\n".join(pending_lines)
        pending_lines = [clean]
        pending_start_line = line_no
        pending_bytes = len(clean)

    if pending_lines:
        yield pending_start_line, "\n".join(pending_lines)


def extract_file_with_parsers(
    input_path: Path,
    output_csv_path: Path,
    rejection_file_path: Path,
    profile_json_path: Path,
    parsers: List[CompiledParser],
    run_id: str,
    progress_callback: Optional[Callable[[int, int, int, int], None]] = None,
) -> Dict[str, Any]:
    """Stream-extract an entire log file using one primary parser (plus optional mixed-format variants)."""
    if not parsers:
        raise ValueError("At least one compiled parser is required")

    output_csv_path.parent.mkdir(parents=True, exist_ok=True)
    rejection_file_path.parent.mkdir(parents=True, exist_ok=True)
    profile_json_path.parent.mkdir(parents=True, exist_ok=True)

    counts: Counter = Counter()
    levels: Counter = Counter()
    components: Counter = Counter()
    services: Counter = Counter()
    labels: Counter = Counter()
    coverage: Counter = Counter()
    parser_match_counts: Counter = Counter()
    min_time: Optional[str] = None
    max_time: Optional[str] = None
    file_size = os.path.getsize(input_path)
    bytes_read = 0

    with (
        input_path.open("r", encoding="utf-8", errors="replace") as src,
        output_csv_path.open("w", encoding="utf-8", newline="") as dst,
        rejection_file_path.open("w", encoding="utf-8") as rej,
    ):
        writer = csv.DictWriter(dst, fieldnames=CANONICAL_FIELDS)
        writer.writeheader()

        for start_line, record_text in iter_logical_records(src, parsers):
            counts["input_lines"] += 1
            bytes_read += len(record_text.encode("utf-8", errors="replace")) + 1
            parsed_row: Optional[Dict[str, Any]] = None
            last_error = "Unrecognized header"

            for parser in parsers:
                try:
                    parsed_row = parser.parse_record(
                        record_text,
                        run_id=run_id,
                        source_file=input_path.name,
                        line_number=start_line,
                    )
                    parser_match_counts[parser.config.format_name] += 1
                    break
                except (RecordParseError, RegexExecutionTimeoutError, ValueError, OverflowError) as exc:
                    last_error = str(exc)

            if parsed_row is None:
                counts["rejected"] += 1
                rej.write(
                    json.dumps(
                        {
                            "line_number": start_line,
                            "reason": last_error,
                            "raw_log": record_text,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            else:
                writer.writerow(parsed_row)
                counts["parsed"] += 1
                levels[parsed_row.get("level_raw") or parsed_row.get("level") or "UNKNOWN"] += 1
                components[parsed_row.get("component") or "(unknown)"] += 1
                services[parsed_row.get("service") or "(unknown)"] += 1
                if parsed_row.get("ground_truth") is not None:
                    labels[str(parsed_row["ground_truth"])] += 1
                for k in (
                    "execution_id",
                    "request_id",
                    "status_code",
                    "latency_ms",
                    "operation_duration_ms",
                    "host",
                    "timestamp_utc",
                ):
                    if parsed_row.get(k) is not None:
                        coverage[k] += 1
                if json.loads(parsed_row["resource_ids"]):
                    coverage["resource_ids"] += 1
                if "physical_ram_mb" in json.loads(parsed_row["attributes"]):
                    coverage["resource_view"] += 1
                ts = parsed_row.get("timestamp")
                if ts:
                    min_time = ts if min_time is None else min(min_time, ts)
                    max_time = ts if max_time is None else max(max_time, ts)

            if progress_callback and counts["input_lines"] % 1000 == 0:
                progress_callback(counts["input_lines"], counts["parsed"], counts["rejected"], min(bytes_read, file_size))

    if progress_callback:
        progress_callback(counts["input_lines"], counts["parsed"], counts["rejected"], file_size)

    input_total = counts["input_lines"]
    profile = {
        "dataset": parsers[0].config.format_name,
        "formats_matched": dict(parser_match_counts),
        "run_id": run_id,
        "source_file": input_path.name,
        "input_lines": input_total,
        "parsed": counts["parsed"],
        "rejected": counts["rejected"],
        "parse_rate": (counts["parsed"] / input_total) if input_total else None,
        "first_timestamp": min_time,
        "last_timestamp": max_time,
        "raw_levels": dict(levels),
        "components": dict(components),
        "services": dict(services),
        "ground_truth_counts": dict(labels),
        "field_coverage": dict(coverage),
    }
    profile_json_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    return profile
