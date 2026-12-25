"""Audit saved AWS evidence offline. No AWS credentials, network or changes.
python scripts/check_monitoring.py --policy config/monitoring.yaml snapshot.jsonl
TSV stdout. Diagnostics stderr. Exit 1 for collection gaps, 2 for invalid input.
"""
import argparse
from collections import defaultdict
import csv
import json
import sys
from urllib.parse import quote

import yaml
from _monitoring_scope import scope


def validate(policy):
    def keys(obj, expected):
        if set(obj) != set(expected.split()):
            raise ValueError("Expected exactly " + expected)

    keys(policy, "schema_version preferred_provider production checks notifications resources")
    if policy["schema_version"] != 1 or policy["preferred_provider"] != "grafana":
        raise ValueError("Unsupported policy version or provider")
    prod = policy["production"]
    keys(prod, "include exclude case_sensitive")
    if type(prod["case_sensitive"]) is not bool or not prod["include"]:
        raise ValueError("Invalid production filter")
    for field in ("include", "exclude"):
        if not isinstance(prod[field], list) or not all(isinstance(x, str) and x for x in prod[field]):
            raise ValueError("Invalid production names")
    if policy["notifications"] != dict(scope="all_alerts", required=["pagerduty", "slack", "email"]):
        raise ValueError("Expected all three notification channels")
    keys(policy["checks"], "cpu_usage memory_usage storage_usage")
    for check in policy["checks"].values():
        keys(check, "comparison threshold unit statistic period_seconds allow_more_sensitive")
        if (check["comparison"] != "greater_than" or check["unit"] != "percent"
                or check["statistic"] != "average" or type(check["period_seconds"]) is not int
                or check["period_seconds"] <= 0 or type(check["allow_more_sensitive"]) is not bool
                or type(check["threshold"]) not in (float, int) or not 0 < check["threshold"] < 100):
            raise ValueError("Unsupported check definition")
    keys(policy["resources"], "ecs_ec2 eks_ec2 rds_instance")
    for kind, value in policy["resources"].items():
        keys(value, "required_checks")
        if set(value["required_checks"]) != {"cpu_usage", "storage_usage" if kind == "rds_instance" else "memory_usage"}:
            raise ValueError("Invalid required checks for " + kind)


def metric(alarm, db):
    key = alarm.get("Namespace"), alarm.get("MetricName")
    if key == ("AWS/RDS" if db else "AWS/EC2", "CPUUtilization"):
        return "cpu_usage"
    if db and key == ("AWS/RDS", "FreeStorageSpace"):
        return "storage_usage"
    if not db and key in (("CWAgent", "mem_used_percent"), ("CWAgent", "mem_available_percent")):
        return "memory_usage"
    return "other"


def assess(alarm, rule, db):
    if not alarm.get("ActionsEnabled"):
        return "DISABLED"
    if alarm.get("StateValue") == "INSUFFICIENT_DATA":
        return "UNVERIFIED_DATA"
    if alarm.get("complex") or "Threshold" not in alarm:
        return "UNVERIFIED_EXPRESSION"
    if (alarm.get("Statistic") != "Average" or alarm.get("Period") != rule["period_seconds"]
            or alarm.get("EvaluationPeriods") != 1 or alarm.get("DatapointsToAlarm", 1) != 1):
        return "REVIEW_WINDOW"
    value = alarm["Threshold"]
    free = alarm["MetricName"] in ("mem_available_percent", "FreeStorageSpace")
    if alarm["MetricName"] == "FreeStorageSpace":
        if not db["gib"] or db["engine"].startswith("aurora") or alarm.get("Unit", "Bytes") != "Bytes":
            return "UNVERIFIED_STORAGE"
        value = value * 100 / (db["gib"] * 2**30)
    elif alarm.get("Unit", "Percent") != "Percent":
        return "REVIEW_UNIT"
    if free:
        value = 100 - value
    strict = "LessThanThreshold" if free else "GreaterThanThreshold"
    inclusive = strict.replace("Than", "ThanOrEqualTo")
    if alarm["ComparisonOperator"] not in (strict, inclusive):
        return "WRONG_DIRECTION"
    if value == rule["threshold"] and alarm["ComparisonOperator"] == strict:
        return "PASS"
    if 0 <= value <= rule["threshold"] and rule["allow_more_sensitive"]:
        return "PASS_EARLIER"
    return "THRESHOLD_MISMATCH"


def routes(alarm, topics):
    channels = dict.fromkeys(("pagerduty", "slack", "email"), "NO")
    evidence = []
    unknown = bool(alarm["other_actions"])
    for arn in alarm["topics"]:
        if arn not in topics:
            unknown = True
            evidence.append(arn + " unavailable")
            continue
        evidence.append(arn)
        for channel, state, subscription in topics[arn]:
            evidence.append(f"{channel} {state} {subscription}")
            if channel == "unknown":
                unknown = True
            elif state == "configured":
                channels[channel] = "YES"
            elif state == "filtered" and channels[channel] != "YES":
                channels[channel] = "UNKNOWN"
    if unknown:
        channels = {k: "UNKNOWN" if v == "NO" else v for k, v in channels.items()}
    if not alarm.get("ActionsEnabled"):
        channels = dict.fromkeys(channels, "DISABLED")
    return dict(**channels, notifications_complete="YES" if set(channels.values()) == {"YES"} else "NO",
                route_evidence=" | ".join(evidence))


def audit(records, policy):
    topics = {t["arn"]: t["routes"] for r in records for t in r.get("topics", [])}
    targets, unresolved = scope(records, policy["production"])
    index = defaultdict(list)
    for r in records:
        for key, reason in r["gaps"].items():
            yield r, dict(result="COLLECTION_GAP", reason=f"{key}: {reason}")
        for alarm in r.get("alarms", []):
            if alarm["complex"] or any(d["Name"] in ("AutoScalingGroupName", "DBClusterIdentifier")
                                       for d in alarm.get("Dimensions", [])):
                yield r, dict(result="REVIEW_SCOPE", reason="Expression, composite or group rule",
                              **details(alarm, topics, r))
            for d in alarm.get("Dimensions", []):
                index[r["account"], r["region"], d["Name"], d["Value"]].append(alarm)
    for r, source, reason in unresolved:
        yield r, dict(result="UNRESOLVED", resource=source, reason=reason)
    for (kind, arn), (r, name, db, reason) in sorted(targets.items()):
        dimension = "DBInstanceIdentifier" if db else "InstanceId"
        search = f"CloudWatch {dimension}={name}"
        link = ("rds/home#database:id=" if db else "ec2/home#InstanceDetails:instanceId=")
        base = dict(resource=arn, kind=kind, reason=reason, searched=search,
                    resource_url=console(r) + link + quote(name, safe=""))
        required = policy["resources"][kind]["required_checks"]
        matches = defaultdict(list)
        for alarm in index[r["account"], r["region"], dimension, name]:
            matches[metric(alarm, db)].append(alarm)
        for check in [*required, "other"]:
            rule = policy["checks"].get(check)
            expected = ""
            if rule:
                expected = f"Average usage >{rule['threshold']}% over {rule['period_seconds']}s"
                if rule["allow_more_sensitive"]:
                    expected += " or earlier"
            if rule and not matches[check]:
                result = "UNVERIFIED" if "alarms" in r["gaps"] else "NO_DIRECT_MATCH"
                if check == "storage_usage" and db["engine"].startswith("aurora"):
                    result = "REVIEW_AURORA"
                yield r, dict(**base, check=check, expected=expected, result=result,
                              notifications_complete="UNKNOWN" if result == "UNVERIFIED" else "N/A")
            for alarm in matches[check]:
                result = assess(alarm, rule, db) if rule else "ADDITIONAL_ALERT"
                yield r, dict(**base, check=check, expected=expected, result=result,
                              allocated_gib=db["gib"] if db else "", **details(alarm, topics, r))


def console(record):
    return f'https://{record["region"]}.console.aws.amazon.com/'


def details(alarm, topics, r):
    link = console(r) + "cloudwatch/home#alarmsV2:alarm/" + quote(alarm["AlarmName"], safe="")
    observed = {k: v for k, v in alarm.items() if k not in ("topics", "AlarmName", "AlarmArn")}
    urls = [f'https://{a.split(":")[3]}.console.aws.amazon.com/sns/v3/home#/topic/{a}'
            for a in alarm["topics"]]
    return dict(alarm=alarm["AlarmArn"], alarm_url=link, topic_urls=" ".join(urls),
                observed=json.dumps(observed, sort_keys=True), migration="COMPARE_WITH_GRAFANA",
                **routes(alarm, topics))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", required=True)
    parser.add_argument("input", nargs="+")
    args = parser.parse_args()
    with open(args.policy) as file:
        policy = yaml.safe_load(file)
    validate(policy)
    records = []
    seen = set()
    for path in args.input:
        with open(path) as file:
            for line in file:
                r = json.loads(line)
                key = r["account"], r["region"]
                if key in seen:
                    parser.error(f"Duplicate account/region {key}")
                if r["region"] != "*":
                    for section in ("capacity", "pools", "databases", "ecs", "eks", "alarms", "topics"):
                        if section not in r and section not in r["gaps"]:
                            parser.error(f"Missing {section} in {key}")
                seen.add(key)
                records.append(r)
    if not records:
        parser.error("No evidence")
    fields = ("account name region observed_at kind resource check result notifications_complete "
              "pagerduty slack email migration expected observed allocated_gib reason searched "
              "resource_url alarm alarm_url topic_urls route_evidence").split()
    writer = csv.DictWriter(sys.stdout, fields, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for r, finding in audit(records, policy):
        writer.writerow(dict(account=r["account"], name=r["name"], region=r["region"],
                             observed_at=r["observed"], **finding))
    return int(any(r["gaps"] for r in records))


if __name__ == "__main__":
    sys.exit(main())
