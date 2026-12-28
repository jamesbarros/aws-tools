"""List regional RDS instances, clusters, endpoints and network references.
python scripts/rds_resources.py [--region REGION] [--expect-account ID]
Existing AWS session. STS identity and RDS DescribeDBInstances/DescribeDBClusters.
Read only. TSV to stdout, diagnostics to stderr. Discard partial output on error.
No SQL access, logical database enumeration or proxy discovery.
"""
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.discovery import endpoint, node, pages, run


def discover(session, report, args):
    rds = session.client("rds")
    prefix = f"arn:{report.partition}:rds:{report.region}:{report.account}:"
    for kind in ("Cluster", "Instance"):
        key = f"DB{kind}"
        for db in pages(rds, f"describe_db_{kind.lower()}s", key + "s"):
            source = node("rds-" + kind.lower(), db[key + "Arn"], db[key + "Identifier"])
            report.resource(source)
            for export in db.get("EnabledCloudwatchLogsExports", []):
                group = f"/aws/rds/{kind.lower()}/{source[2]}/{export}"
                arn = f"arn:{report.partition}:logs:{report.region}:{report.account}:log-group:{group}"
                report.edge(source, "expected_log_group", node("log-group", arn, group), export)
            subnet = db.get("DBSubnetGroup")
            if kind == "Instance":
                subnet = (subnet or {}).get("DBSubnetGroupName")
                if db.get("DBClusterIdentifier"):
                    name = db["DBClusterIdentifier"]
                    report.edge(source, "member_of", node("rds-cluster", prefix + "cluster:" + name, name),
                                "DBClusterIdentifier")
            if subnet:
                report.edge(source, "uses", node("db-subnet-group", prefix + "subgrp:" + subnet, subnet),
                            "DBSubnetGroup")
            for sg in db.get("VpcSecurityGroups", []):
                report.edge(source, "uses", report.ec2("security-group", sg["VpcSecurityGroupId"]),
                            "VpcSecurityGroups")
            for field in ("Endpoint", "ReaderEndpoint"):
                address = db.get(field)
                if isinstance(address, dict):
                    address = address.get("Address")
                if address:
                    report.edge(source, "exposes", endpoint(address), field)
            for address in db.get("CustomEndpoints", []):
                report.edge(source, "exposes", endpoint(address), "CustomEndpoints")


if __name__ == "__main__":
    run(discover, __doc__)
