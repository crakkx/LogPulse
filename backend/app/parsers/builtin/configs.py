"""Built-in registered parser configurations (OpenStack, HDFS, BGL, and standard log formats)."""
from typing import List

from app.schemas.parser_config import ParserConfig, SecondaryPatternRule


def get_builtin_parser_configs() -> List[ParserConfig]:
    """Return built-in declarative parser specifications ordered from most specific to general."""
    return [
        ParserConfig(
            format_name="openstack",
            parser_type="builtin",
            builtin_handler="openstack",
            description="[Origin] Date Time PID Level Component [Context] Message (OpenStack Nova logs)",
            format_signatures=["nova-api.log", "nova-compute.log", "nova-scheduler.log", "req-"],
            header_pattern=(
                r"^(?:(?P<origin>\S+)\s+)?(?P<date>\d{4}-\d{2}-\d{2})\s+"
                r"(?P<time>\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+(?P<pid>\d+)\s+"
                r"(?P<level>\S+)\s+(?P<component>\S+)\s+"
                r"(?:\[(?P<context>[^\]]*)\]\s*)?(?P<message>.*)$"
            ),
            required_fields=["date", "time", "pid", "level", "component", "message"],
            optional_fields=["origin", "context"],
            field_mappings={
                "origin": "origin_log",
                "pid": "execution_id",
                "level": "level",
                "component": "component",
                "message": "message",
            },
            timestamp_formats=["%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"],
            secondary_patterns=[
                SecondaryPatternRule(
                    name="http_request",
                    source_field="message",
                    pattern=r'"(?P<http_method>[A-Z]+)\s+(?P<http_path>\S+)\s+HTTP/[\d.]+"\s+status:\s*(?P<status_code>\d+)\s+len:\s*(?P<response_bytes>\d+)\s+time:\s*(?P<latency_ms>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)',
                    target_field="latency_ms",
                    data_type="float",
                    transform="seconds_to_ms",
                    unit="ms",
                ),
                SecondaryPatternRule(
                    name="operation_duration",
                    source_field="message",
                    pattern=r"\bTook\s+(?P<operation_duration_ms>\d+(?:\.\d+)?)\s+seconds\b",
                    target_field="operation_duration_ms",
                    data_type="float",
                    transform="seconds_to_ms",
                    unit="ms",
                ),
            ],
            multiline_strategy="single_line",
        ),
        ParserConfig(
            format_name="bgl",
            parser_type="builtin",
            builtin_handler="bgl",
            description="Label Epoch Date Node LocalTimestamp NodeRepeat Type Component Level Message (BlueGene/L logs)",
            format_signatures=["RAS KERNEL", "UNKNOWN_LOCATION", "R02-M"],
            header_pattern=(
                r"^(?P<label>\S+)\s+(?P<epoch>\d+)\s+(?P<date>\d{4}\.\d{2}\.\d{2})\s+"
                r"(?P<node>\S+)\s+(?P<time>\d{4}-\d{2}-\d{2}-\d{2}\.\d{2}\.\d{2}\.\d+)\s+"
                r"(?P<node_repeat>\S+)\s+(?P<type>\S+)\s+(?P<component>\S+)\s+"
                r"(?P<level>\S+)\s+(?P<message>.*)$"
            ),
            required_fields=["label", "epoch", "date", "node", "time", "component", "level", "message"],
            field_mappings={
                "label": "label_code",
                "epoch": "epoch_seconds",
                "node": "host",
                "component": "component",
                "level": "level",
                "message": "message",
            },
            timestamp_formats=["%Y-%m-%d-%H.%M.%S.%f"],
            multiline_strategy="single_line",
        ),
        ParserConfig(
            format_name="hdfs",
            parser_type="builtin",
            builtin_handler="hdfs",
            description="Date(YYMMDD) Time(HHMMSS) PID Level Component: Message (Hadoop HDFS logs)",
            format_signatures=["dfs.DataNode", "dfs.FSNamesystem", "blk_"],
            header_pattern=(
                r"^(?P<date>\d{6})\s+(?P<time>\d{6})\s+(?P<pid>\d+)\s+"
                r"(?P<level>\S+)\s+(?P<component>[^:\s]+):\s*(?P<message>.*)$"
            ),
            required_fields=["date", "time", "pid", "level", "component", "message"],
            field_mappings={
                "pid": "execution_id",
                "level": "level",
                "component": "component",
                "message": "message",
            },
            timestamp_formats=["%y%m%d%H%M%S"],
            multiline_strategy="single_line",
        ),
        ParserConfig(
            format_name="apache_nginx_access",
            parser_type="regex",
            description="Apache / Nginx Combined & Common HTTP Access Logs",
            format_signatures=['"GET ', '"POST ', '"HTTP/1.', '"HTTP/2'],
            header_pattern=(
                r'^(?P<host>\S+)\s+\S+\s+(?P<user>\S+)\s+\[(?P<timestamp>[^\]]+)\]\s+'
                r'"(?P<http_method>[A-Z]+)\s+(?P<http_path>\S+)(?:\s+HTTP/[\d.]+)?"\s+'
                r'(?P<status_code>\d{3})\s+(?P<response_bytes>\d+|-)'
                r'(?:\s+"(?P<referer>[^"]*)"\s+"(?P<user_agent>[^"]*)")?(?P<trailing>.*)$'
            ),
            required_fields=["host", "timestamp", "http_method", "http_path", "status_code"],
            optional_fields=["response_bytes", "referer", "user_agent"],
            field_mappings={
                "host": "host",
                "timestamp": "timestamp",
                "http_method": "http_method",
                "http_path": "http_path",
                "status_code": "status_code",
                "response_bytes": "response_bytes",
            },
            timestamp_formats=["%d/%b/%Y:%H:%M:%S %z", "%d/%b/%Y:%H:%M:%S"],
            field_transforms={"status_code": "int", "response_bytes": "int"},
            secondary_patterns=[
                SecondaryPatternRule(
                    name="request_time_seconds",
                    source_field="raw_log",
                    pattern=r"(?:rt|request_time)=(?P<latency_ms>\d+(?:\.\d+)?)",
                    target_field="latency_ms",
                    data_type="float",
                    transform="seconds_to_ms",
                    unit="ms",
                )
            ],
            multiline_strategy="single_line",
        ),
        ParserConfig(
            format_name="kubernetes_cri",
            parser_type="regex",
            description="Kubernetes CRI container logs (RFC3339Nano timestamp + stream + flag + message)",
            format_signatures=[" stdout F ", " stderr F ", " stdout P ", " stderr P "],
            header_pattern=(
                r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2}))\s+"
                r"(?P<stream>stdout|stderr)\s+(?P<cri_flag>[FP])\s+(?P<message>.*)$"
            ),
            required_fields=["timestamp", "stream", "message"],
            field_mappings={
                "timestamp": "timestamp",
                "stream": "component",
                "message": "message",
            },
            timestamp_formats=["ISO8601"],
            multiline_strategy="single_line",
        ),
        ParserConfig(
            format_name="docker_json",
            parser_type="json",
            description="Docker json-file logging driver (log, stream, time)",
            format_signatures=['"stream":', '"time":', '"log":'],
            json_required_keys=["log", "stream", "time"],
            required_fields=["timestamp", "message"],
            field_mappings={
                "time": "timestamp",
                "stream": "component",
                "log": "message",
            },
            timestamp_formats=["ISO8601"],
            multiline_strategy="single_line",
        ),
        ParserConfig(
            format_name="syslog_rfc5424",
            parser_type="regex",
            description="RFC 5424 structured syslog (<PRI>VERSION TIMESTAMP HOST APP PROCID MSGID SD MSG)",
            format_signatures=["<", ">1 "],
            header_pattern=(
                r"^<(?P<pri>\d{1,3})>(?P<syslog_version>\d+)\s+"
                r"(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\s+"
                r"(?P<host>\S+)\s+(?P<service>\S+)\s+(?P<execution_id>\S+)\s+(?P<msgid>\S+)\s+"
                r"(?P<structured_data>-|\[.*?\])\s+(?P<message>.*)$"
            ),
            required_fields=["timestamp", "host", "service", "message"],
            field_mappings={
                "timestamp": "timestamp",
                "host": "host",
                "service": "service",
                "execution_id": "execution_id",
                "message": "message",
            },
            timestamp_formats=["ISO8601"],
            multiline_strategy="single_line",
        ),
        ParserConfig(
            format_name="syslog_rfc3164",
            parser_type="regex",
            description="BSD / RFC 3164 Syslog (MMM DD HH:MM:SS host process[pid]: message)",
            format_signatures=["systemd[", "sshd[", "kernel:"],
            header_pattern=(
                r"^(?P<timestamp>(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+"
                r"(?P<host>\S+)\s+(?P<service>[A-Za-z0-9_.\-/]+?)(?:\[(?P<execution_id>\d+)\])?:\s+(?P<message>.*)$"
            ),
            required_fields=["timestamp", "host", "service", "message"],
            field_mappings={
                "timestamp": "timestamp",
                "host": "host",
                "service": "service",
                "execution_id": "execution_id",
                "message": "message",
            },
            timestamp_formats=["%b %d %H:%M:%S"],
            multiline_strategy="single_line",
        ),
        ParserConfig(
            format_name="java_logback",
            parser_type="regex",
            description="Standard Java Logback / Log4j2 application logs with multiline stack traces",
            format_signatures=["INFO ", "ERROR ", "WARN ", " - "],
            header_pattern=(
                r"^(?P<timestamp>\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}[.,]\d{3})\s+"
                r"\[(?P<execution_id>[^\]]+)\]\s+(?P<level>TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL)\s+"
                r"(?P<component>[A-Za-z0-9_.$]+)\s+-\s+(?P<message>.*)$"
            ),
            required_fields=["timestamp", "level", "component", "message"],
            field_mappings={
                "timestamp": "timestamp",
                "execution_id": "execution_id",
                "level": "level",
                "component": "component",
                "message": "message",
            },
            timestamp_formats=[
                "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%d %H:%M:%S,%f",
                "%Y-%m-%dT%H:%M:%S.%f",
            ],
            multiline_strategy="indent_or_traceback",
        ),
        ParserConfig(
            format_name="python_logging",
            parser_type="regex",
            description="Standard Python logging module format (timestamp - logger - level - message)",
            format_signatures=[" - INFO - ", " - ERROR - ", " - WARNING - ", "Traceback (most recent call last):"],
            header_pattern=(
                r"^(?P<timestamp>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:[.,]\d{3,6})?)\s+-\s+"
                r"(?P<component>[A-Za-z0-9_.-]+)\s+-\s+"
                r"(?P<level>DEBUG|INFO|WARNING|WARN|ERROR|CRITICAL|FATAL)\s+-\s+(?P<message>.*)$"
            ),
            required_fields=["timestamp", "component", "level", "message"],
            field_mappings={
                "timestamp": "timestamp",
                "component": "component",
                "level": "level",
                "message": "message",
            },
            timestamp_formats=[
                "%Y-%m-%d %H:%M:%S,%f",
                "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%d %H:%M:%S",
            ],
            multiline_strategy="indent_or_traceback",
        ),
    ]
