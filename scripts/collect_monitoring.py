"""Collect read-only AWS monitoring evidence as JSON Lines on stdout.
Choose --current or --all --role ROLE_NAME. Select --region REGION (repeatable)
or --all-regions. Supply --contexts JSON_FILE or --skip-kubernetes or --ecs-rds-only.
Uses existing credentials, STS, Organizations, regional readers and optionally
trusted kubectl contexts. See docs/aws-audit.md. Gaps on stderr and exit 1.
"""
import argparse
from datetime import datetime, timezone
import json
import sys

import boto3
from botocore.exceptions import BotoCoreError, ClientError

import _aws_monitoring as aws
import ecs_resources
import eks_resources
from _accounts import active_accounts, member
from _discovery import Report, pages


class Edges(Report):
    """Reuse existing workload readers without writing intermediate files."""
    def __init__(self, account, region, partition):
        self.account, self.region, self.partition = account, region, partition
        self.rows = []

    def edge(self, source, relation, target, evidence, qualifier=""):
        if target[0] in ("", "ecs-cluster", "ecs-service", "ecs-task-definition", "capacity-provider",
                         "autoscaling-group", "dns-endpoint", "ec2-instance", "node-reference",
                         "target-group", "log-driver", "log-group", "launch-type", "eks-cluster", "eks-node") or relation == "owned_by":
            self.rows.append([source, relation, target, evidence, qualifier])


def collect(session, account, name, region, partition, contexts, *, ecs_rds_only=False):
    row = dict(account=account, name=name, region=region, partition=partition,
               observed=datetime.now(timezone.utc).isoformat(), gaps={})
    print(account, region, file=sys.stderr)

    def workloads(kind):
        report = Edges(account, region, partition)
        if kind == "ecs":
            ecs_resources.discover(session, report, None, enrich=False)
        else:
            eks = session.client("eks")
            for cluster in pages(eks, "list_clusters", "clusters"):
                info = eks.describe_cluster(name=cluster)["cluster"]
                arn = info["arn"]
                report.resource(("eks-cluster", arn, cluster))
                context = contexts.get(arn)
                if not context:
                    row["gaps"][arn] = "no kubectl context"
                    continue
                config = eks_resources.kubectl(context, "config", "view", "--minify", "-o", "json")
                entry, = config["clusters"]
                if entry["cluster"]["server"].rstrip("/") != info["endpoint"].rstrip("/"):
                    raise ValueError("context mismatch")
                eks_resources.inventory(report, arn, context)
        return report.rows

    readers = ("databases", "capacity", "pools", "ecs", "eks", "alarms", "topics")
    if ecs_rds_only:
        readers = ("databases", "ecs", "alarms", "topics")
        row["inventory"] = "ecs-rds-v1"
    for key in readers:
        try:
            if key in ("ecs", "eks"):
                row[key] = workloads(key)
            elif ecs_rds_only and key == "databases":
                row["db_clusters"] = []
                row[key] = list(aws.databases(session, row["db_clusters"]))
            elif ecs_rds_only and key == "topics":
                row[key] = list(aws.topics(session, detailed=True, gaps=row["gaps"]))
            else:
                row[key] = list(getattr(aws, key)(session))
        except ClientError as error:
            row["gaps"][key] = error.operation_name + " " + error.response["Error"]["Code"]
        except (BotoCoreError, OSError, ValueError, KeyError, RuntimeError) as error:
            row["gaps"][key] = type(error).__name__
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all", action="store_true")
    scope.add_argument("--current", action="store_true")
    parser.add_argument("--role")
    regions = parser.add_mutually_exclusive_group(required=True)
    regions.add_argument("--all-regions", action="store_true")
    regions.add_argument("--region", action="append")
    kube = parser.add_mutually_exclusive_group(required=True)
    kube.add_argument("--ecs-rds-only", action="store_true")
    kube.add_argument("--contexts")
    kube.add_argument("--skip-kubernetes", action="store_true")
    args = parser.parse_args()
    if args.all != bool(args.role):
        parser.error("Provide --role only and always with --all")
    contexts = {}
    if args.contexts:
        with open(args.contexts) as file:
            contexts = json.load(file)
        if not isinstance(contexts, dict) or not all(isinstance(v, str) and v for v in contexts.values()):
            parser.error("Expected cluster ARN to context name mapping")
    root = boto3.Session()
    if not root.region_name:
        parser.error("Set AWS_DEFAULT_REGION for the initial session")
    identity = root.client("sts").get_caller_identity()
    current, partition = identity["Account"], identity["Arn"].split(":")[1]
    print(identity["Arn"], file=sys.stderr)
    # Account names are essential even in a one-account pilot.
    accounts = [(account, name) for account, name in active_accounts(root).items()
                if args.all or account == current]
    if not accounts:
        sys.exit("No matching active accounts")
    failed = False
    for account, name in accounts:
        try:
            session = member(root, current, account, partition, args.role)
            targets = args.region or [r["RegionName"] for r in session.client("ec2").describe_regions()["Regions"]]
            if not targets:
                raise RuntimeError("No enabled regions")
            for region in sorted(set(targets)):
                # Regional clients use the same temporary identity.
                credentials = session.get_credentials().get_frozen_credentials()
                regional = boto3.Session(credentials.access_key, credentials.secret_key,
                                         credentials.token, region_name=region)
                record = collect(regional, account, name, region, partition, contexts, ecs_rds_only=args.ecs_rds_only)
                if record["gaps"]:
                    failed = True
                    print(account, region, record["gaps"], file=sys.stderr)
                print(json.dumps(record), flush=True)
        except (ClientError, BotoCoreError, RuntimeError) as error:
            failed = True
            reason = error.response["Error"]["Code"] if isinstance(error, ClientError) else type(error).__name__
            print(account, reason, file=sys.stderr)
            print(json.dumps(dict(account=account, name=name, region="*", partition=partition,
                                  observed=datetime.now(timezone.utc).isoformat(), gaps={"account": reason})))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
