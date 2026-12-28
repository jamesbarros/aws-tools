"""Offline CloudWatch evidence and first-hop SNS routing shared by both TSV reports."""
import argparse
import csv
import json
import sys
from collections import defaultdict

from _monitoring_scope import scope

POLICY = dict(include=["-prod"], exclude=["non-prod"], case_sensitive=False)
FIELDS = ("account account_name region observed resource cluster service instance association "
          "source_alarm alarm alarm_arn state enabled namespace metric dimensions comparison threshold "
          "statistic period evaluations transition action topic protocol destination status subscription").split()


def production(name):
    text = name.casefold()
    return "-prod" in text and "non-prod" not in text


def routes(alarm, topics):
    """Keep non-SNS actions and empty transitions distinct from inaccessible topics."""
    for transition, actions in alarm["actions"].items():
        if not actions and transition == "ALARM":
            yield dict(transition=transition, status="no_alarm_action")
        for arn in actions:
            if ":sns:" not in arn:
                yield dict(transition=transition, action=arn, status="non_sns")
                continue
            subs = topics.get(arn)
            if not subs:
                yield dict(transition=transition, topic=arn,
                           status="topic_unknown" if subs is None else "no_subscriptions")
            for sub in subs or []:
                yield dict(transition=transition, topic=arn, **sub)


def report(records, kind, resources, match):
    """Join by account, region and dimensions, never by alarm name."""
    topics = {t["arn"]: t["subscribers"] for r in records for t in r.get("topics", [])}
    linked = set()
    if kind == "databases":
        targets, unresolved = scope(records, POLICY)
        linked = {arn for typ, arn in targets if typ == "rds_instance"}
        for r, key, _ in unresolved:
            print(r["account"], r["region"], "unresolved dependency", key, file=sys.stderr)

    metrics = defaultdict(list)
    for r in records:
        parents = defaultdict(list)
        for a in r.get("alarms", []):
            for child in a.get("children", []):
                parents[child].append(a)
        for a in r.get("alarms", []):
            for m in a["inputs"] or [a]:
                account = m.get("AccountId") or r["account"]
                dims = {d["Name"]: d["Value"] for d in m.get("Dimensions", [])}
                if not dims:
                    continue
                pending, seen = [a], set()
                while pending:
                    current = pending.pop()
                    if current["AlarmArn"] in seen:
                        continue
                    seen.add(current["AlarmArn"])
                    metrics[account, r["region"]].append((current, m, dims, a))
                    for key in ("AlarmName", "AlarmArn"):
                        pending.extend(parents[current[key]])

    for r in records:
        if kind not in r:
            continue
        for item in resources(r, linked):
            row = dict(account=r["account"], account_name=r["name"], region=r["region"],
                       observed=r["observed"], **item)
            row.pop("groups", None)
            row.pop("hosts", None)
            found = False
            for alarm, metric, dims, source in metrics[r["account"], r["region"]]:
                association = match(item, dims)
                if not association:
                    continue
                found = True
                if source["inputs"]:
                    association += "_metric_input"
                if source is not alarm:
                    association += "_composite"
                evidence = dict(row, source_alarm=source["AlarmArn"], association=association, alarm=alarm["AlarmName"],
                                alarm_arn=alarm["AlarmArn"], state=alarm["StateValue"],
                                enabled=alarm["ActionsEnabled"], namespace=metric.get("Namespace"),
                                metric=metric.get("MetricName"), dimensions=json.dumps(dims, sort_keys=True),
                                comparison=alarm.get("ComparisonOperator"), threshold=alarm.get("Threshold"),
                                statistic=alarm.get("Statistic"), period=alarm.get("Period"),
                                evaluations=alarm.get("EvaluationPeriods"))
                for route in routes(alarm, topics):
                    yield dict(evidence, **route)
            if not found:
                yield dict(row, status="no_dimension_match" if "alarms" in r else "alarms_unknown")


def main(kind, resources, match):
    parser = argparse.ArgumentParser(description=__import__("__main__").__doc__)
    parser.add_argument("snapshot")
    args = parser.parse_args()
    try:
        with open(args.snapshot, encoding="utf-8") as file:
            records = [json.loads(line) for line in file]
        if not records or len({(r["account"], r["region"]) for r in records}) != len(records):
            parser.error("Empty snapshot or duplicate account/region")
        for r in records:
            if "account" not in r["gaps"]:
                if r.get("inventory") != "ecs-rds-v1":
                    parser.error("Collect a fresh snapshot with --ecs-rds-only")
                for key in ("ecs", "databases", "alarms", "topics"):
                    if key not in r and key not in r["gaps"]:
                        parser.error("Incomplete snapshot")
            if r["gaps"]:
                print(r["account"], r["region"], r["gaps"], file=sys.stderr)
            indirect = sum(a["complex"] and not a["inputs"] for a in r.get("alarms", []))
            if indirect:
                print(r["account"], r["region"], indirect, "indirect alarms require review", file=sys.stderr)
        writer = csv.DictWriter(sys.stdout, FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(report(records, kind, resources, match))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        parser.error("Cannot read snapshot or write report: " + type(error).__name__)
    sys.exit(int(any(r["gaps"] for r in records)))
