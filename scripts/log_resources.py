"""Read CloudWatch Logs metadata only. No event messages or secret reads.
python scripts/log_resources.py --region us-east-1 [--streams /group ...]
Needs STS, DescribeLogGroups and (for named groups) DescribeLogStreams.
TSV stdout, errors stderr. Compare stream timestamps with the expected cadence.
"""
from datetime import datetime, timezone
import re
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.discovery import node, pages, run


def discover(session, report, args):
    logs = session.client("logs")
    groups = {}
    for item in pages(logs, "describe_log_groups", "logGroups"):
        name = item["logGroupName"]
        group = node("log-group", item["arn"].removesuffix(":*"), name)
        groups[name] = group
        retention = str(item.get("retentionInDays", "never"))
        report.edge(group, "retention_days", node("days", retention), "DescribeLogGroups")
    for name in args.streams:
        if name not in groups:
            raise ValueError(f"Requested log group not found: {name}")
        for item in pages(logs, "describe_log_streams", "logStreams", logGroupName=name):
            stream = item["logStreamName"]
            ms = item.get("lastEventTimestamp")
            stamp = datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat() if ms is not None else ""
            report.edge(groups[name], "has_stream", node("log-stream", stream, stream),
                        "lastEventTimestamp", stamp)
            for instance in re.findall(r"(?<![a-zA-Z0-9])i-(?:[0-9a-f]{17}|[0-9a-f]{8})(?![a-zA-Z0-9])", stream):
                report.edge(report.ec2("ec2-instance", instance), "possible_log_group",
                            groups[name], "instance-id-in-stream-name", stamp)


if __name__ == "__main__":
    run(discover, __doc__, logging=True)
