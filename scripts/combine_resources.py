"""Join successful ECS and RDS discovery TSVs across accounts, entirely offline.
python scripts/combine_resources.py ecs.tsv rds.tsv > dependencies.tsv
One row per workload/container/reference/match. Also retain unlinked databases.
Cluster members are monitoring candidates, not proof of traffic. No AWS calls.
"""
import argparse
import csv
from collections import defaultdict
import sys

from _discovery import HEADER


FIELDS = ("account_id region cluster service task compute task_definition scope container "
          "variable endpoint database match rds_arn cluster_arn rds_log_groups "
          "log_driver log_group_arn stream_prefix observed_at").split()


def read(paths):
    for path in paths:
        with open(path, newline="", encoding="utf-8") as file:
            rows = csv.DictReader(file, delimiter="\t")
            if rows.fieldnames != HEADER:
                raise ValueError(f"{path}: expected discovery TSV")
            for row in rows:
                if None in row or None in row.values():
                    raise ValueError(f"{path}: malformed row {rows.line_num}")
                if list(row.values()) != HEADER:  # aws_org_run repeats each header
                    yield row


def combine(rows):
    parent, placement, logs, drivers = {}, {}, {}, {}
    overrides, databases, linked = set(), set(), set()
    members, exports, endpoints = defaultdict(set), defaultdict(set), defaultdict(set)
    references = defaultdict(list)
    raw_refs = []
    revisions = {}
    workloads = []
    for row in rows:
        src, rel, dst = row["source_id"], row["relationship"], row["target_id"]
        evidence = row["evidence"]
        if row["source_type"] in ("rds-instance", "rds-cluster"):
            databases.add(src)
        if rel == "exposes":
            endpoints[dst].add(src)
        elif rel == "member_of" and row["target_type"] == "rds-cluster":
            members[dst].add(src)
            parent[src] = dst
        elif rel == "expected_log_group":
            exports[src].add(dst)
        elif rel == "belongs_to":
            parent[src] = dst
        elif rel == "runs_on":
            placement[src] = dst
        elif rel == "logging":
            drivers.setdefault(src, {})[evidence] = dst
        elif rel == "writes_to":
            logs[src, evidence] = (dst, row["qualifier"])
        elif rel == "overrides":
            overrides.add((src, evidence))
        elif row["target_type"] == "dns-endpoint":
            raw_refs.append((src, evidence, dst, row["qualifier"]))
        elif rel in ("uses", "configured_for") and row["target_type"] == "ecs-task-definition":
            workloads.append(row)
            revisions[src] = dst

    for src, evidence, host, db in raw_refs:
        names = drivers.get(revisions.get(src, src), {})
        name = max((n for n in names if evidence.startswith(n + ".")), key=len, default=None)
        if name:
            references[src, name].append((evidence[len(name)+1:], host, db))

    def database(arn):
        cluster = arn if ":cluster:" in arn else parent.get(arn, "")
        linked.update((arn, cluster))
        return dict(rds_arn=arn, cluster_arn=cluster,
                    rds_log_groups=";".join(sorted(exports[arn] | exports[cluster])))

    for row in workloads:
        src, td = row["source_id"], row["target_id"]
        task = src if row["source_type"] == "ecs-task" else ""
        owner = parent.get(task, "") if task else src
        service = owner if ":service/" in owner else ""
        base = dict(account_id=row["account_id"], region=row["region"], task=task,
                    cluster=parent.get(service, "") if service else owner, service=service,
                    compute=placement.get(task, ""), task_definition=td,
                    scope="task" if task else "desired", observed_at=row["observed_at"])
        if td not in drivers:
            raise ValueError("Missing container metadata. Regenerate ECS discovery TSVs.")
        for name, driver in drivers[td].items():
            group, prefix = logs.get((td, name), ("", ""))
            base.update(container=name, log_driver=driver, log_group_arn=group, stream_prefix=prefix)
            key = task if (task, name) in overrides else td
            refs = references[key, name]
            if not refs:
                yield dict(base, match="no_endpoint_observed")
            for variable, host, db in refs:
                item = dict(base, variable=variable, endpoint=host, database=db)
                candidates = endpoints[host]
                if len(candidates) != 1:
                    yield dict(item, match="ambiguous" if candidates else "unresolved")
                    continue
                target, = candidates
                if members[target]:
                    for instance in sorted(members[target]):
                        yield dict(item, match="cluster_member", **database(instance))
                else:
                    yield dict(item, match="endpoint", **database(target))
    for arn in sorted(databases - linked):
        yield dict(match="no_ecs_match", **database(arn))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+")
    args = parser.parse_args()
    writer = csv.DictWriter(sys.stdout, FIELDS, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    try:
        writer.writerows(combine(read(args.files)))
    except (ValueError, OSError, csv.Error) as error:
        sys.exit(str(error))
