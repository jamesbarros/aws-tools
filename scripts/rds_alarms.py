"""Inventory production RDS instances and their CloudWatch/SNS actions.
python scripts/rds_alarms.py snapshot.jsonl > rds.tsv
Offline, no credentials or writes. TSV stdout, gaps stderr. See docs/aws-alarms.md.
"""
from _alarm_inventory import main, production


def resources(record, linked):
    """Include standalone databases and databases referenced from production ECS."""
    for db in record["databases"]:
        cluster = db.get("cluster") or ""
        if db["arn"] in linked or any(production(n) for n in (record["name"], db["name"], cluster)):
            yield dict(resource=db["arn"], cluster=cluster, instance=db["name"])


def match(resource, dims):
    if "DBInstanceIdentifier" in dims:
        return "instance" if dims["DBInstanceIdentifier"] == resource["instance"] else ""
    if resource["cluster"] and dims.get("DBClusterIdentifier") == resource["cluster"]:
        return "db_cluster"
    return ""


if __name__ == "__main__":
    main("databases", resources, match)
