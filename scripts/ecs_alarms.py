"""Inventory production ECS clusters and services and their CloudWatch/SNS actions.
python scripts/ecs_alarms.py snapshot.jsonl > ecs.tsv
Offline, no credentials or writes. TSV stdout, gaps stderr. See docs/aws-alarms.md.
"""
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.alarm_inventory import main
from lib.scope import production


def resources(record, linked):
    """Match service metrics within their own cluster. Keep cluster alarms separate."""
    groups, parents, hosts = {}, {}, {}
    for src, rel, dst, *_ in record["ecs"]:
        if rel == "belongs_to":
            parents[src[1]] = dst[1]
        elif rel == "runs_on" and dst[0] == "ec2-instance":
            hosts[src[1]] = dst[2]
    placements = {}
    for task, host in hosts.items():
        owner = parents.get(task)
        placements.setdefault(owner, set()).add(host)
        if owner in parents:
            placements.setdefault(parents[owner], set()).add(host)
    for src, rel, dst, *_ in record["ecs"]:
        if rel == "registered_with":
            groups.setdefault(src[1], set()).add(dst[1].split(":")[-1])
    for src, rel, dst, *_ in record["ecs"]:
        kind, arn, name = src
        if kind == "ecs-cluster" and not rel:
            cluster, service = name, ""
        elif kind == "ecs-service" and rel == "belongs_to":
            cluster, service = dst[2], name
        else:
            continue
        if any(production(n) for n in (record["name"], cluster, service)):
            yield dict(resource=arn, cluster=cluster, service=service, groups=groups.get(arn, set()),
                       hosts=placements.get(arn, set()))


def match(resource, dims):
    if dims.get("InstanceId") in resource["hosts"]:
        return "task_host"
    if dims.get("TargetGroup") in resource["groups"]:
        return "target_group"
    if dims.get("ClusterName") != resource["cluster"]:
        return ""
    if dims.get("ServiceName", "") == resource["service"]:
        return "service" if resource["service"] else "cluster"
    return ""


if __name__ == "__main__":
    main("ecs", resources, match)
