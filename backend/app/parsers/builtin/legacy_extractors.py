"""Preserved built-in extractors for OpenStack, HDFS, and BGL matching scripts/logpulse_parse.py."""
import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

from app.core.constants import CANONICAL_FIELDS, LEVELS

UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
BLOCK = re.compile(r"\bblk_-?\d+\b")
IP = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\d.])")
HTTP = re.compile(
    r'"(?P<method>[A-Z]+) (?P<path>\S+) HTTP/[\d.]+"\s+'
    r"status:\s*(?P<status>\d+)\s+len:\s*(?P<size>\d+)\s+"
    r"time:\s*(?P<seconds>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
)
DURATION = re.compile(r"\bTook\s+(\d+(?:\.\d+)?)\s+seconds\b")
RESOURCE_VIEW = re.compile(
    r"\bname=(\S+)\s+phys_ram=(\d+)MB\s+used_ram=(\d+)MB\s+"
    r"phys_disk=(\d+)GB\s+used_disk=(\d+)GB\s+"
    r"total_vcpus=(\d+)\s+used_vcpus=(\d+)"
)
INSTANCE_BRACKET_RE = re.compile(r"\[instance:\s*(" + UUID + r")\]", re.I)
FOR_INSTANCE_RE = re.compile(r"\bfor instance\s+(" + UUID + r")\b", re.I)
SERVERS_PATH_RE = re.compile(r"/servers/(" + UUID + r")(?=/|$|\?)", re.I)
HDFS_ENDPOINT_RE = {
    "src": re.compile(r"\bsrc:\s*/?((?:\d{1,3}\.){3}\d{1,3}(?::\d+)?)"),
    "dest": re.compile(r"\bdest:\s*/?((?:\d{1,3}\.){3}\d{1,3}(?::\d+)?)"),
}
HDFS_SIZE_RE = re.compile(r"\bsize\s+(\d+)\b")


def _unique(values: List[str]) -> List[str]:
    return list(dict.fromkeys(values))


def compute_log_id(dataset: str, run_id: str, source_file: str, line_number: int) -> str:
    key = f"{dataset}\0{run_id}\0{source_file}\0{line_number}"
    return hashlib.sha256(key.encode()).hexdigest()[:24]


def apply_builtin_postprocess(
    handler: str,
    groups: Dict[str, Any],
    raw: str,
    run_id: str,
    source_file: str,
    line_number: int,
) -> Dict[str, Any]:
    """Exact parity extraction matching scripts/logpulse_parse.py for OpenStack, HDFS, and BGL."""
    raw_level = groups["level"]
    row: Dict[str, Any] = dict.fromkeys(CANONICAL_FIELDS)
    row.update(
        log_id=compute_log_id(handler, run_id, source_file, line_number),
        dataset=handler,
        run_id=run_id,
        source_file=source_file,
        line_number=line_number,
        component=groups["component"],
        level=LEVELS.get(raw_level.upper(), "UNKNOWN"),
        level_raw=raw_level,
        message=groups["message"],
        raw_log=raw,
    )
    msg = groups["message"]
    attrs: Dict[str, Any] = {}
    ids: List[str] = []

    if handler == "bgl":
        local = datetime.strptime(groups["time"], "%Y-%m-%d-%H.%M.%S.%f")
        epoch = int(groups["epoch"])
        utc = datetime.fromtimestamp(epoch, timezone.utc).replace(
            microsecond=local.microsecond
        )
        row.update(
            timestamp=local.isoformat(),
            timestamp_utc=utc.isoformat(),
            epoch_seconds=epoch,
            service="bgl",
            host=None if groups["node"] == "UNKNOWN_LOCATION" else groups["node"],
            ground_truth=int(groups["label"] != "-"),
            label_code=groups["label"],
        )
        if row["host"]:
            ids.append(row["host"])
        attrs.update(
            node=groups["node"],
            repeated_node=groups["node_repeat"],
            event_type=groups["type"],
            header_date=groups["date"],
            utc_offset_seconds=int(
                (local - utc.replace(tzinfo=None)).total_seconds()
            ),
        )
    elif handler == "hdfs":
        local = datetime.strptime(groups["date"] + groups["time"], "%y%m%d%H%M%S")
        row.update(
            timestamp=local.isoformat(),
            execution_id=groups["pid"],
            service=groups["component"].split("$")[0],
        )
        ids = _unique(BLOCK.findall(msg))
        attrs["referenced_endpoints"] = _unique(IP.findall(msg))
        for key, endpoint_re in HDFS_ENDPOINT_RE.items():
            endpoint = endpoint_re.search(msg)
            if endpoint:
                attrs[key + "_endpoint"] = endpoint.group(1)
        size = HDFS_SIZE_RE.search(msg)
        if size:
            attrs["block_size_bytes"] = int(size.group(1))
    else:  # openstack
        local = datetime.fromisoformat(groups["date"] + "T" + groups["time"])
        origin = groups.get("origin")
        service = origin.split(".log")[0] if origin and ".log" in origin else None
        if not service and groups["component"].startswith("nova."):
            part = groups["component"].split(".")[1]
            service = {
                "osapi_compute": "nova-api",
                "api": "nova-api",
                "metadata": "nova-api",
                "compute": "nova-compute",
                "virt": "nova-compute",
                "scheduler": "nova-scheduler",
            }.get(part)
        context = (groups.get("context") or "").split()
        # Preserve exact context vs [instance: ...] disambiguation from logpulse_parse.py
        if context and context[0] != "-" and not context[0].startswith("req-"):
            msg = "[" + groups["context"] + "] " + msg
            row["message"] = msg
            context = []
        row.update(
            timestamp=local.isoformat(),
            origin_log=origin,
            service=service,
            execution_id=groups["pid"],
        )
        if context and context[0].startswith("req-"):
            row["request_id"] = context[0]
            if len(context) >= 3:
                attrs["user_id"] = None if context[1] == "-" else context[1]
                attrs["project_id"] = None if context[2] == "-" else context[2]
        attrs["context"] = context
        ids = _unique(
            INSTANCE_BRACKET_RE.findall(msg) + FOR_INSTANCE_RE.findall(msg)
        )
        http = HTTP.search(msg)
        if http:
            h = http.groupdict()
            row.update(
                http_method=h["method"],
                http_path=h["path"],
                status_code=int(h["status"]),
                response_bytes=int(h["size"]),
                latency_ms=round(float(h["seconds"]) * 1000, 6),
            )
            ids = _unique(ids + SERVERS_PATH_RE.findall(h["path"]))
            attrs["client_endpoints"] = _unique(IP.findall(msg[: http.start()]))
        duration = DURATION.search(msg)
        if duration:
            row["operation_duration_ms"] = round(float(duration.group(1)) * 1000, 6)
        rv = RESOURCE_VIEW.search(msg)
        if rv:
            host, *values = rv.groups()
            row["host"] = host
            attrs.update(
                dict(
                    zip(
                        (
                            "physical_ram_mb",
                            "used_ram_mb",
                            "physical_disk_gb",
                            "used_disk_gb",
                            "total_vcpus",
                            "used_vcpus",
                        ),
                        map(int, values),
                    )
                )
            )
        attrs["referenced_endpoints"] = _unique(IP.findall(msg))

    row["resource_ids"] = json.dumps(ids, separators=(",", ":"))
    row["attributes"] = json.dumps(attrs, separators=(",", ":"), ensure_ascii=False)
    return row
