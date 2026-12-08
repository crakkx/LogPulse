#!/usr/bin/env python3
"""LogPulse phase 1: streaming regex parsing of LogHub samples/full files.

Use --run-id to identify independent experiments. Never use ground_truth or
label_code as detector features. timestamps are source-local unless timestamp_utc
is populated; BGL's epoch seconds anchor its UTC time.
"""
import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

PATTERNS = {
    "bgl": re.compile(
        r"^(?P<label>\S+)\s+(?P<epoch>\d+)\s+(?P<date>\d{4}\.\d{2}\.\d{2})\s+"
        r"(?P<node>\S+)\s+(?P<time>\d{4}-\d{2}-\d{2}-\d{2}\.\d{2}\.\d{2}\.\d+)\s+"
        r"(?P<node_repeat>\S+)\s+(?P<type>\S+)\s+(?P<component>\S+)\s+"
        r"(?P<level>\S+)\s+(?P<message>.*)$"
    ),
    "hdfs": re.compile(
        r"^(?P<date>\d{6})\s+(?P<time>\d{6})\s+(?P<pid>\d+)\s+"
        r"(?P<level>\S+)\s+(?P<component>[^:\s]+):\s*(?P<message>.*)$"
    ),
    "openstack": re.compile(
        r"^(?:(?P<origin>\S+)\s+)?(?P<date>\d{4}-\d{2}-\d{2})\s+"
        r"(?P<time>\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+(?P<pid>\d+)\s+"
        r"(?P<level>\S+)\s+(?P<component>\S+)\s+"
        r"(?:\[(?P<context>[^\]]*)\]\s*)?(?P<message>.*)$"
    ),
}
# Fixed schema. Lists/objects are JSON encoded inside CSV cells.
FIELDS = [
    "log_id", "dataset", "run_id", "source_file", "line_number",
    "origin_log", "timestamp", "timestamp_utc", "epoch_seconds",
    "service", "component", "level", "level_raw", "host",
    "execution_id", "request_id", "resource_ids", "message",
    "http_method", "http_path", "status_code", "latency_ms",
    "response_bytes", "operation_duration_ms", "attributes",
    "ground_truth", "label_code", "raw_log",
]
LEVELS = {"WARN": "WARNING", "FATAL": "CRITICAL", "SEVERE": "ERROR",
          "ERR": "ERROR", "CRIT": "CRITICAL", "TRACE": "TRACE",
          "DEBUG": "DEBUG", "INFO": "INFO", "NOTICE": "NOTICE",
          "WARNING": "WARNING", "ERROR": "ERROR", "CRITICAL": "CRITICAL",
          "AUDIT": "AUDIT"}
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
def unique(values):
    return list(dict.fromkeys(values))

def parse_line(dataset, raw, run_id, source_file, line_number):
    m = PATTERNS[dataset].fullmatch(raw)
    if not m:
        raise ValueError("Unrecognized header")
    g = m.groupdict()
    raw_level = g["level"]
    row = dict.fromkeys(FIELDS)
    key = f"{dataset}\0{run_id}\0{source_file}\0{line_number}"
    row.update(log_id=hashlib.sha256(key.encode()).hexdigest()[:24],
               dataset=dataset, run_id=run_id, source_file=source_file,
               line_number=line_number, component=g["component"],
               level=LEVELS.get(raw_level.upper(), "UNKNOWN"),
               level_raw=raw_level, message=g["message"], raw_log=raw)
    msg = g["message"]
    attrs = {}
    ids = []
    if dataset == "bgl":
        local = datetime.strptime(g["time"], "%Y-%m-%d-%H.%M.%S.%f")
        epoch = int(g["epoch"])
        utc = datetime.fromtimestamp(epoch, timezone.utc).replace(
            microsecond=local.microsecond)
        row.update(timestamp=local.isoformat(), timestamp_utc=utc.isoformat(),
                   epoch_seconds=epoch, service="bgl",
                   host=None if g["node"] == "UNKNOWN_LOCATION" else g["node"],
                   ground_truth=int(g["label"] != "-"), label_code=g["label"])
        if row["host"]:
            ids.append(row["host"])
        attrs.update(node=g["node"], repeated_node=g["node_repeat"],
                     event_type=g["type"], header_date=g["date"],
                     utc_offset_seconds=int((local - utc.replace(tzinfo=None)).total_seconds()))
    elif dataset == "hdfs":
        local = datetime.strptime(g["date"] + g["time"], "%y%m%d%H%M%S")
        row.update(timestamp=local.isoformat(), execution_id=g["pid"],
                   service=g["component"].split("$")[0])
        ids = unique(BLOCK.findall(msg))
        attrs["referenced_endpoints"] = unique(IP.findall(msg))
        for key in ("src", "dest"):
            endpoint = re.search(r"\b" + key + r":\s*/?((?:\d{1,3}\.){3}\d{1,3}(?::\d+)?)", msg)
            if endpoint:
                attrs[key + "_endpoint"] = endpoint.group(1)
        size = re.search(r"\bsize\s+(\d+)\b", msg)
        if size:
            attrs["block_size_bytes"] = int(size.group(1))
    else:
        local = datetime.fromisoformat(g["date"] + "T" + g["time"])
        origin = g["origin"]
        service = origin.split(".log")[0] if origin and ".log" in origin else None
        if not service and g["component"].startswith("nova."):
            part = g["component"].split(".")[1]
            service = {"osapi_compute": "nova-api", "api": "nova-api",
                       "metadata": "nova-api", "compute": "nova-compute",
                       "virt": "nova-compute", "scheduler": "nova-scheduler"}.get(part)
        context = (g["context"] or "").split()
        # The optional context must not consume a message's [instance: ...].
        if context and context[0] != "-" and not context[0].startswith("req-"):
            msg = "[" + g["context"] + "] " + msg
            row["message"] = msg
            context = []
        row.update(timestamp=local.isoformat(), origin_log=origin,
                   service=service, execution_id=g["pid"])
        if context and context[0].startswith("req-"):
            row["request_id"] = context[0]
            if len(context) >= 3:
                attrs["user_id"] = None if context[1] == "-" else context[1]
                attrs["project_id"] = None if context[2] == "-" else context[2]
        attrs["context"] = context
        ids = unique(re.findall(r"\[instance:\s*(" + UUID + r")\]", msg, re.I)
                     + re.findall(r"\bfor instance\s+(" + UUID + r")\b", msg, re.I))
        http = HTTP.search(msg)
        if http:
            h = http.groupdict()
            row.update(http_method=h["method"], http_path=h["path"],
                       status_code=int(h["status"]), response_bytes=int(h["size"]),
                       latency_ms=round(float(h["seconds"])*1000, 6))
            ids = unique(ids + re.findall(r"/servers/(" + UUID + r")(?=/|$|\?)", h["path"], re.I))
            # Addresses before the request are client/proxy endpoints, not server host.
            attrs["client_endpoints"] = unique(IP.findall(msg[:http.start()]))
        duration = DURATION.search(msg)
        if duration:
            row["operation_duration_ms"] = round(float(duration.group(1))*1000, 6)
        rv = RESOURCE_VIEW.search(msg)
        if rv:
            host, *values = rv.groups()
            row["host"] = host
            attrs.update(dict(zip(
                ("physical_ram_mb", "used_ram_mb", "physical_disk_gb",
                 "used_disk_gb", "total_vcpus", "used_vcpus"), map(int, values))))
        attrs["referenced_endpoints"] = unique(IP.findall(msg))
    row["resource_ids"] = json.dumps(ids, separators=(",", ":"))
    row["attributes"] = json.dumps(attrs, separators=(",", ":"), ensure_ascii=False)
    return row

def process(dataset, input_path, output, run_id=None):
    input_path, output = Path(input_path), Path(output)
    run_id = run_id or input_path.stem
    output.parent.mkdir(parents=True, exist_ok=True)
    rejects = output.with_suffix(".rejects.jsonl")
    report_path = output.with_suffix(".profile.json")
    if input_path.resolve() in {x.resolve() for x in (output, rejects, report_path)}:
        raise ValueError("Output paths must not overwrite input")
    counts, levels, components, services, labels, coverage = (Counter() for _ in range(6))
    min_time = max_time = None
    with input_path.open(encoding="utf-8", errors="replace") as src, \
         output.open("w", encoding="utf-8", newline="") as dst, \
         rejects.open("w", encoding="utf-8") as rej:
        writer = csv.DictWriter(dst, fieldnames=FIELDS)
        writer.writeheader()
        for n, line in enumerate(src, 1):
            raw = line.rstrip("\r\n")
            counts["input_lines"] += 1
            try:
                row = parse_line(dataset, raw, run_id, input_path.name, n)
            except (ValueError, OverflowError) as exc:
                counts["rejected"] += 1
                rej.write(json.dumps({"line_number": n, "reason": str(exc),
                                      "raw_log": raw}, ensure_ascii=False) + "\n")
                continue
            writer.writerow(row)
            counts["parsed"] += 1
            levels[row["level_raw"]] += 1
            components[row["component"]] += 1
            services[row["service"] or "(unknown)"] += 1
            if row["ground_truth"] is not None:
                labels[str(row["ground_truth"])] += 1
            for k in ("host", "execution_id", "request_id", "status_code",
                      "latency_ms", "operation_duration_ms", "timestamp_utc"):
                if row[k] is not None:
                    coverage[k] += 1
            if json.loads(row["resource_ids"]):
                coverage["resource_ids"] += 1
            if "physical_ram_mb" in json.loads(row["attributes"]):
                coverage["resource_view"] += 1
            ts = row["timestamp"]
            min_time = ts if min_time is None else min(min_time, ts)
            max_time = ts if max_time is None else max(max_time, ts)
    report = {"dataset": dataset, "run_id": run_id, "source_file": input_path.name,
              "input_lines": counts["input_lines"], "parsed": counts["parsed"],
              "rejected": counts["rejected"],
              "parse_rate": counts["parsed"]/counts["input_lines"] if counts["input_lines"] else None,
              "first_timestamp": min_time, "last_timestamp": max_time,
              "raw_levels": dict(levels), "components": dict(components),
              "services": dict(services), "ground_truth_counts": dict(labels),
              "field_coverage": dict(coverage)}
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=PATTERNS, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-id", help="Unique experiment/run name; defaults to input stem")
    args = parser.parse_args()
    process(args.dataset, args.input, args.output, args.run_id)

if __name__ == "__main__":
    main()
