"""Common CLI, authenticated session and provisional discovery output."""
import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path
import sys

import boto3
from botocore.exceptions import BotoCoreError, ClientError


HEADER = ("record_type account_id region source_type source_id source_name "
          "relationship target_type target_id target_name qualifier evidence "
          "discovered_by observed_at").split()


def pages(client, operation, key, **kwargs):
    for page in client.get_paginator(operation).paginate(**kwargs):
        yield from page[key]


def node(kind, identifier, name=None):
    if name is None:
        name = identifier.rsplit("/", 1)[-1]
    return kind, identifier, name


def endpoint(address):
    host = address.lower().rstrip(".")
    return node("dns-endpoint", host)


class Report:
    def __init__(self, identity, region):
        self.account = identity["Account"]
        self.region = region
        self.partition = identity["Arn"].split(":")[1]
        self.writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
        self.writer.writerow(HEADER)

    def ec2(self, kind, identifier):
        path = {"ec2-instance": "instance", "security-group": "security-group",
                "network-interface": "network-interface", "subnet": "subnet"}[kind]
        arn = f"arn:{self.partition}:ec2:{self.region}:{self.account}:{path}/{identifier}"
        return node(kind, arn, identifier)

    def resource(self, source):
        self.edge(source, "", ("", "", ""), "")

    def edge(self, source, relation, target, evidence, qualifier=""):
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.writer.writerow(["relationship" if relation else "resource",
                              self.account, self.region, *source, relation, *target,
                              qualifier, evidence, Path(sys.argv[0]).name, stamp])


def run(scan, description, kubernetes=False, logging=False):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--region")
    parser.add_argument("--expect-account")
    if kubernetes:
        parser.add_argument("--context", action="append", required=True)
    if logging:
        parser.add_argument("--streams", metavar="GROUP", action="append", default=[])
    args = parser.parse_args()
    try:
        session = boto3.Session(region_name=args.region)
        if not session.region_name:
            parser.error("Supply --region or configure the AWS service region")
        identity = session.client("sts").get_caller_identity()
        print(identity["Arn"], session.region_name, file=sys.stderr)
        if args.expect_account is not None and args.expect_account != identity["Account"]:
            raise ValueError("Unexpected AWS account")
        scan(session, Report(identity, session.region_name), args)
    except ClientError as error:
        sys.exit(f"{error.operation_name} failed: {error.response['Error']['Code']}")
    except (BotoCoreError, OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
