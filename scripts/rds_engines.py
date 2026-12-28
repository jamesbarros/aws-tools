"""Classify production DB engines offline. No AWS calls or credentials.
python3 scripts/rds_engines.py aws.jsonl [--all] > engines.tsv
Reads one --ecs-rds-only snapshot. TSV stdout, summary and limitations stderr.
Counts apply only to supplied accounts and regions. See README.md.
"""
import argparse
from collections import Counter
import csv
import json
import sys

from _alarm_inventory import POLICY, production
from _monitoring_scope import scope
from rds_alarms import resources


def family(engine):
    """Cluster membership alone cannot distinguish Aurora from Multi-AZ DB clusters."""
    if engine in ("aurora", "aurora-mysql", "aurora-postgresql"):
        return "Aurora"
    if engine in ("mysql", "postgres", "mariadb") or engine.startswith(
            ("oracle-", "sqlserver-", "db2-", "custom-oracle-", "custom-sqlserver-")):
        return "RDS"
    return "Other/unknown"


def inventory(records, include_all):
    linked = set()
    if not include_all:
        targets, unresolved = scope(records, POLICY)
        linked = {arn for kind, arn in targets if kind == "rds_instance"}
        if unresolved:
            print(len(unresolved), "unresolved workload references. Check --all.", file=sys.stderr)
    for r in records:
        if "databases" not in r:
            continue
        selected = None if include_all else {item["resource"] for item in resources(r, linked)}
        location = (r["account"], r["name"], r["region"])
        members = set()
        for db in r["databases"]:
            cluster = db.get("cluster") or ""
            members.add(cluster)
            if include_all or db["arn"] in selected:
                yield (*location, db["name"], cluster, db["engine"], family(db["engine"]))
        for c in r.get("db_clusters", []):
            if c["name"] not in members and (include_all or production(r["name"]) or production(c["name"])):
                yield (*location, "", c["name"], c["engine"], family(c["engine"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    parser.add_argument("--all", action="store_true", help="include every collected database")
    args = parser.parse_args()
    try:
        with open(args.snapshot, encoding="utf-8") as file:
            records = [json.loads(line) for line in file]
        if not records or len({(r["account"], r["region"]) for r in records}) != len(records):
            parser.error("Empty snapshot or duplicate account/region")
        incomplete = False
        for r in records:
            gaps = r["gaps"]
            if "account" not in gaps:
                if r.get("inventory") != "ecs-rds-v1":
                    parser.error("Expected --ecs-rds-only snapshot")
                for key in ("databases", "ecs"):
                    if key not in r and key not in gaps:
                        parser.error("Incomplete record")
            for key in ("account", "databases", "ecs"):
                if key in gaps and not (key == "ecs" and args.all):
                    print(r["account"], r["region"], key, gaps[key], file=sys.stderr)
                    incomplete = True
        rows = list(inventory(records, args.all))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.error("Invalid or unreadable snapshot: " + type(error).__name__)
    if any("databases" in r and "db_clusters" not in r for r in records):
        print("Older snapshot: clusters without instances may be absent.", file=sys.stderr)
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow("account account_name region instance cluster engine family".split())
    writer.writerows(rows)
    counts = Counter(row[-1] for row in rows if row[3])
    clusters = {(*row[:3], row[4]) for row in rows if row[4] and row[-1] == "Aurora"}
    print(f"Instances: RDS={counts['RDS']} Aurora={counts['Aurora']} Other/unknown={counts['Other/unknown']}"
          f" | Distinct Aurora clusters={len(clusters)}", file=sys.stderr)
    return int(incomplete)


if __name__ == "__main__":
    sys.exit(main())
