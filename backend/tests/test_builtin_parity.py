"""Tests verifying built-in OpenStack, HDFS, and BGL extraction parity and known-format detection."""
import csv
import importlib.util
from pathlib import Path

from app.core.constants import CANONICAL_FIELDS
from app.parsers.builtin.configs import get_builtin_parser_configs
from app.parsers.generic import CompiledParser, extract_file_with_parsers
from app.services.format_detection.detector import FormatDetectionService


REPO_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "legacy_logpulse_parse", REPO_ROOT / "scripts" / "logpulse_parse.py"
)
assert _spec and _spec.loader
_legacy_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_legacy_mod)
legacy_parse_line = _legacy_mod.parse_line


def test_openstack_full_parity_with_processed_csv(tmp_path):
    raw_openstack = REPO_ROOT / "raw" / "openstack_normal1.log"
    ref_csv = REPO_ROOT / "processed" / "openstack.csv"
    assert raw_openstack.exists() and ref_csv.exists()

    openstack_cfg = next(c for c in get_builtin_parser_configs() if c.format_name == "openstack")
    compiled = CompiledParser(openstack_cfg)

    out_csv = tmp_path / "openstack.csv"
    out_rej = tmp_path / "openstack.rejects.jsonl"
    out_prof = tmp_path / "openstack.profile.json"

    profile = extract_file_with_parsers(
        input_path=raw_openstack,
        output_csv_path=out_csv,
        rejection_file_path=out_rej,
        profile_json_path=out_prof,
        parsers=[compiled],
        run_id="openstack_normal1",
    )

    assert profile["input_lines"] == 52312
    assert profile["parsed"] == 52311
    assert profile["rejected"] == 1

    # Row-by-row exact comparison against processed/openstack.csv
    with out_csv.open("r", encoding="utf-8", newline="") as f_new, ref_csv.open(
        "r", encoding="utf-8", newline=""
    ) as f_ref:
        r_new = csv.DictReader(f_new)
        r_ref = csv.DictReader(f_ref)
        assert list(r_new.fieldnames or []) == CANONICAL_FIELDS
        assert list(r_ref.fieldnames or []) == CANONICAL_FIELDS

        checked = 0
        for row_new, row_ref in zip(r_new, r_ref):
            assert row_new == row_ref, f"Mismatch at line {row_ref['line_number']}"
            checked += 1
        assert checked == 52311


def test_hdfs_extraction_parity():
    raw_hdfs = REPO_ROOT / "raw" / "HDFS.log"
    assert raw_hdfs.exists()

    hdfs_cfg = next(c for c in get_builtin_parser_configs() if c.format_name == "hdfs")
    compiled = CompiledParser(hdfs_cfg)

    with raw_hdfs.open("r", encoding="utf-8", errors="replace") as f:
        lines = [next(f).rstrip("\r\n") for _ in range(150)]

    for idx, line in enumerate(lines, 1):
        expected = legacy_parse_line("hdfs", line, "hdfs_test", "HDFS.log", idx)
        actual = compiled.parse_record(line, "hdfs_test", "HDFS.log", idx)
        for col in CANONICAL_FIELDS:
            exp_val = "" if expected[col] is None else str(expected[col])
            act_val = "" if actual[col] is None else str(actual[col])
            assert act_val == exp_val, f"HDFS mismatch on {col} at line {idx}"


def test_bgl_extraction_parity():
    raw_bgl = REPO_ROOT / "BGL" / "BGL.log"
    assert raw_bgl.exists()

    bgl_cfg = next(c for c in get_builtin_parser_configs() if c.format_name == "bgl")
    compiled = CompiledParser(bgl_cfg)

    with raw_bgl.open("r", encoding="utf-8", errors="replace") as f:
        lines = [next(f).rstrip("\r\n") for _ in range(150)]

    for idx, line in enumerate(lines, 1):
        expected = legacy_parse_line("bgl", line, "bgl_test", "BGL.log", idx)
        actual = compiled.parse_record(line, "bgl_test", "BGL.log", idx)
        for col in CANONICAL_FIELDS:
            exp_val = "" if expected[col] is None else str(expected[col])
            act_val = "" if actual[col] is None else str(actual[col])
            assert act_val == exp_val, f"BGL mismatch on {col} at line {idx}"


def test_known_format_detection_all_builtins(test_env):
    samples = {
        "openstack": [
            'nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO nova.osapi_compute.wsgi.server [req-38101a0b-2096-447d-96ea-a692162415ae 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] 10.11.10.1 "GET /v2/54fadb412c4e40cdbaed9335e4c35a9e/servers/detail HTTP/1.1" status: 200 len: 1893 time: 0.2477829',
            "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:00:04.500 2931 INFO nova.compute.manager [req-3ea4052c-895d-4b64-9e2d-04d64c4d94ab - - - - -] [instance: b9000564-fe1a-409b-b8cc-1e88b294cd1d] VM Started (Lifecycle Event)",
        ],
        "hdfs": [
            "081109 203518 143 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.19.102:54106 dest: /10.250.19.102:50010",
            "081109 203519 145 INFO dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-1608999687919862906 terminating",
        ],
        "bgl": [
            "- 1117838570 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.42.50.363779 R02-M1-N0-C:J12-U11 RAS KERNEL INFO instruction cache parity error corrected",
            "KERNMNTF 1117838575 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.42.55.100000 R02-M1-N0-C:J12-U11 RAS KERNEL FATAL machine check interrupt",
        ],
        "apache_nginx_access": [
            '192.168.1.10 - frank [10/Oct/2024:13:55:36 +0000] "GET /api/v1/health HTTP/1.1" 200 512 "-" "curl/8.4.0"',
            '10.0.0.5 - - [10/Oct/2024:13:55:37 +0000] "POST /api/v1/orders HTTP/1.1" 502 1024 "https://app.local" "Mozilla/5.0"',
        ],
        "kubernetes_cri": [
            "2025-01-15T10:20:30.123456789Z stdout F Worker started on port 8000",
            "2025-01-15T10:20:31.000001000Z stderr F Retrying downstream connection",
        ],
        "docker_json": [
            '{"log":"Server listening on :8080\\n","stream":"stdout","time":"2025-01-15T10:20:30.123456Z"}',
            '{"log":"Connection reset by peer\\n","stream":"stderr","time":"2025-01-15T10:20:31.123456Z"}',
        ],
        "syslog_rfc3164": [
            "May 16 00:00:01 web-01 sshd[1234]: Accepted publickey for deploy from 10.0.0.2 port 51234",
            "May 16 00:00:05 web-01 systemd[1]: Started LogPulse worker service.",
        ],
        "java_logback": [
            "2025-02-01 12:00:00.123 [http-nio-8080-exec-1] INFO  com.example.OrderController - Request completed",
            "2025-02-01 12:00:01.456 [http-nio-8080-exec-2] ERROR com.example.OrderController - Failed saving order",
        ],
        "python_logging": [
            "2025-02-01 12:00:00,123 - app.worker - INFO - Job started",
            "2025-02-01 12:00:01,456 - app.worker - ERROR - Failed to connect to broker",
        ],
    }

    with test_env["session_factory"]() as db:
        detector = FormatDetectionService(db)
        for expected_fmt, lines in samples.items():
            res = detector.detect(lines)
            assert res.matched, f"Expected format '{expected_fmt}' to be detected"
            assert res.primary_parser is not None
            assert res.primary_parser.log_format.name == expected_fmt
