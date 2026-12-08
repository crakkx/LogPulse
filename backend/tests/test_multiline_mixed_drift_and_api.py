"""Tests for multiline records, mixed-format logs, format drift, exploration accuracy, and FastAPI routes."""
import json

from app.parsers.builtin.configs import get_builtin_parser_configs
from app.parsers.generic import CompiledParser


def test_multiline_java_stacktrace_preservation(client):
    java_log = (
        "2025-02-01 12:00:00.100 [http-nio-8080-exec-1] INFO  com.example.App - Boot complete\n"
        "2025-02-01 12:00:01.200 [http-nio-8080-exec-2] ERROR com.example.Service - Unhandled exception\n"
        "java.lang.IllegalStateException: Invalid state transition\n"
        "\tat com.example.Service.process(Service.java:88)\n"
        "\tat com.example.Controller.handle(Controller.java:42)\n"
        "Caused by: java.io.IOException: Socket closed\n"
        "\tat com.example.Net.read(Net.java:19)\n"
        "2025-02-01 12:00:02.300 [http-nio-8080-exec-3] WARN  com.example.App - Retrying job\n"
    ).encode("utf-8")

    up = client.post("/api/v1/uploads", files={"file": ("java_stack.log", java_log, "text/plain")})
    assert up.status_code == 201
    proc = client.post(f"/api/v1/uploads/{up.json()['id']}/process")
    job = client.get(f"/api/v1/jobs/{proc.json()['id']}").json()

    assert job["status"] == "completed"
    assert job["format_name"] == "java_logback"
    assert job["total_records"] == 3
    assert job["parsed_records"] == 3
    assert job["rejected_records"] == 0
    assert job["llm_invocation_count"] == 0

    logs = client.get(f"/api/v1/results/{job['id']}/logs").json()
    assert logs["total"] == 3
    err_rec = logs["items"][1]
    assert err_rec["line_number"] == "2"
    assert "java.lang.IllegalStateException" in err_rec["raw_log"]
    assert "Caused by: java.io.IOException" in err_rec["raw_log"]
    assert "Socket closed" in err_rec["message"]


def test_mixed_format_file_detection_and_extraction(client):
    mixed_lines = [
        '192.168.1.10 - frank [10/Oct/2024:13:55:36 +0000] "GET /api/v1/items HTTP/1.1" 200 512 "-" "curl/8.4.0"',
        '192.168.1.11 - - [10/Oct/2024:13:55:37 +0000] "POST /api/v1/items HTTP/1.1" 500 128 "-" "curl/8.4.0"',
        '192.168.1.12 - - [10/Oct/2024:13:55:38 +0000] "GET /api/v1/health HTTP/1.1" 200 64 "-" "curl/8.4.0"',
        "2025-02-01 12:00:00,123 - app.worker - INFO - Worker started",
        "2025-02-01 12:00:01,456 - app.worker - ERROR - Upstream database timeout",
        "2025-02-01 12:00:02,789 - app.worker - WARNING - Slow query observed",
    ] * 2

    up = client.post(
        "/api/v1/uploads",
        files={"file": ("mixed.log", ("\n".join(mixed_lines) + "\n").encode("utf-8"), "text/plain")},
    )
    assert up.status_code == 201
    proc = client.post(f"/api/v1/uploads/{up.json()['id']}/process")
    job = client.get(f"/api/v1/jobs/{proc.json()['id']}").json()

    assert job["status"] == "completed"
    assert job["parsed_records"] == 12
    assert job["rejected_records"] == 0
    assert job["llm_invocation_count"] == 0
    assert len(job["parsers_used"]) == 2
    used_formats = {p["format_name"] for p in job["parsers_used"]}
    assert used_formats == {"apache_nginx_access", "python_logging"}


def test_format_drift_detection_warning(client):
    # Start, middle, and end have valid Kubernetes CRI lines so sample passes,
    # while >40% of middle body contains corrupted/unseen format lines -> triggers format drift!
    valid_line = "2025-01-15T10:20:30.123456789Z stdout F Healthy worker tick"
    drift_line = "UNEXPECTED_DRIFT_FORMAT ||| random unparseable payload ###"
    lines = (
        [valid_line] * 16
        + [drift_line] * 20
        + [valid_line] * 16
        + [drift_line] * 20
        + [valid_line] * 16
    )
    # Wait: sampler samples head/middle/end; let's force parser_version_id or put valid lines at head/mid/tail!
    cri_parsers = [p for p in client.get("/api/v1/parsers").json() if p["format_name"] == "kubernetes_cri"]
    cri_id = cri_parsers[0]["id"]

    up = client.post(
        "/api/v1/uploads",
        files={"file": ("drift.log", ("\n".join(lines) + "\n").encode("utf-8"), "text/plain")},
    )
    proc = client.post(
        f"/api/v1/uploads/{up.json()['id']}/process",
        json={"parser_version_id": cri_id},
    )
    job = client.get(f"/api/v1/jobs/{proc.json()['id']}").json()
    assert job["status"] == "completed_with_warnings"
    assert job["format_drift_detected"] is True
    assert job["rejected_records"] == 40
    assert "drift" in (job["error_message"] or "").lower()

    rej_resp = client.get(f"/api/v1/jobs/{job['id']}/rejections")
    assert rej_resp.status_code == 200
    assert rej_resp.json()["total"] == 40


def test_api_endpoints_exploration_sandbox_and_overview(client):
    # Upload OpenStack snippet (20 valid + 1 malformed => 95.24% >= 95% detection threshold)
    valid_200 = 'nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO nova.osapi_compute.wsgi.server [req-38101a0b-2096-447d-96ea-a692162415ae 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] 10.11.10.1 "GET /v2/54fadb412c4e40cdbaed9335e4c35a9e/servers/detail HTTP/1.1" status: 200 len: 1893 time: 0.250'
    valid_500 = 'nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:01:00.008 25746 INFO nova.osapi_compute.wsgi.server [req-9bc36dd9-91c5-4314-898a-47625eb93b09 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] 10.11.10.1 "POST /v2/54fadb412c4e40cdbaed9335e4c35a9e/servers HTTP/1.1" status: 500 len: 256 time: 0.500'
    os_lines = [valid_200] * 19 + [
        valid_500,
        "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:02:00.356 2931 ERROR oslo_service.periodic_task",
    ]
    up = client.post(
        "/api/v1/uploads",
        files={"file": ("mini_os.log", ("\n".join(os_lines) + "\n").encode("utf-8"), "text/plain")},
        data={"auto_process": "true", "run_id": "mini_os_run"},
    )
    assert up.status_code == 201
    job_id = up.json()["job_id"]
    assert job_id

    # Health & Ready
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200

    # SSE event stream for completed job terminates cleanly
    sse = client.get(f"/api/v1/jobs/{job_id}/events")
    assert sse.status_code == 200
    assert "data:" in sse.text

    # Results, exploration JSON & MD, metrics, services, patterns, logs
    res = client.get(f"/api/v1/jobs/{job_id}/results").json()
    assert res["job"]["parsed_records"] == 20
    assert res["job"]["rejected_records"] == 1

    exp_json = client.get(f"/api/v1/results/{job_id}/exploration").json()
    grp = exp_json["groups"][0]
    assert grp["total_logs"] == 20
    assert grp["metrics"]["latency_ms"]["mean"] == 262.5
    assert grp["http_status_counts"] == {"200": 19, "500": 1}

    exp_md = client.get(f"/api/v1/results/{job_id}/exploration?format=md")
    assert exp_md.status_code == 200
    assert "# LogPulse" in exp_md.text

    metrics = client.get(f"/api/v1/results/{job_id}/metrics?metric_name=latency_ms").json()
    assert len(metrics["histogram"]) >= 1

    svcs = client.get(f"/api/v1/results/{job_id}/services").json()
    assert "nova-api" in svcs["services"]

    pats = client.get(f"/api/v1/results/{job_id}/patterns").json()
    assert pats["tracked_distinct_patterns"] == 2

    filtered_logs = client.get(f"/api/v1/results/{job_id}/logs?status_code=500").json()
    assert filtered_logs["total"] == 1

    # Parser registry endpoints + sandbox + activate
    parsers = client.get("/api/v1/parsers").json()
    assert len(parsers) >= 10
    os_parser = next(p for p in parsers if p["format_name"] == "openstack")
    detail = client.get(f"/api/v1/parsers/{os_parser['log_format_id']}").json()
    assert detail["format_name"] == "openstack"
    assert len(client.get(f"/api/v1/parsers/{os_parser['log_format_id']}/versions").json()) >= 1

    sandbox = client.post(
        f"/api/v1/parsers/{os_parser['id']}/validate",
        json={"sample_lines": [os_lines[0]]},
    ).json()
    assert sandbox["validation_report"]["validation_score"] == 1.0
    assert sandbox["extracted_preview"][0]["matched"] is True

    act = client.post(f"/api/v1/parsers/{os_parser['id']}/activate")
    assert act.status_code == 200

    # Schema & overview endpoints
    all_fields = client.get("/api/v1/schema/fields").json()
    assert len([f for f in all_fields if f["is_canonical"]]) == 28
    ov = client.get("/api/v1/overview").json()
    assert ov["total_uploaded_files"] >= 1
    assert ov["total_processed_logs"] >= 2
