"""Count production monitoring candidates by type across one Config aggregator.
python scripts/production_counts.py --aggregator NAME [--region AGGREGATOR_REGION]
Uses existing credentials for STS identity, Organizations ListAccounts and
Config SelectAggregateResourceConfig. Read only. No member account role changes.
TSV on stdout after successful reads. Diagnostics on stderr. See README for filters.
"""
import argparse
from collections import Counter
import json
import sys

import boto3
from botocore.exceptions import BotoCoreError, ClientError


TYPES = (
    "AWS::ElasticLoadBalancingV2::LoadBalancer",
    "AWS::ElasticLoadBalancingV2::TargetGroup",
    "AWS::CloudFront::Distribution",
    "AWS::Route53::HealthCheck",
    "AWS::RDS::DBInstance",
    "AWS::SQS::Queue",
    "AWS::ECS::Cluster",
    "AWS::ECS::Service",
    "AWS::EKS::Cluster",
    "AWS::EC2::Instance",
    "AWS::ACM::Certificate",
)
QUERY = (
    "SELECT accountId, resourceType, resourceName, tags WHERE resourceType IN ("
    + ", ".join(f"'{kind}'" for kind in TYPES) + ")"
)


def production_account(name):
    name = name.casefold()
    return "-prod" in name and "non-prod" not in name


def production_resource(row):
    name = row.get("resourceName") or ""
    if "-prod" in name.casefold():
        return True
    # EC2 commonly uses a Name tag. Config can represent tags as pairs or a map.
    tags = row.get("tags") or []
    if isinstance(tags, dict):
        return "-prod" in (tags.get("Name") or "").casefold()
    return any(tag["key"] == "Name" and "-prod" in (tag.get("value") or "").casefold()
               for tag in tags)


def count_resources(organizations, config, aggregator):
    accounts = {}
    for page in organizations.get_paginator("list_accounts").paginate():
        for account in page["Accounts"]:
            accounts[account["Id"]] = production_account(account["Name"])

    counts = Counter()
    pages = config.get_paginator("select_aggregate_resource_config").paginate(
        ConfigurationAggregatorName=aggregator, Expression=QUERY, MaxResults=100
    )
    for page in pages:
        for result in page["Results"]:
            row = json.loads(result)
            account = row["accountId"]
            if account not in accounts:
                raise ValueError(f"Config account {account} absent from Organizations")
            if accounts[account] or production_resource(row):
                counts[row["resourceType"]] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aggregator", required=True)
    parser.add_argument("--region", help="Region hosting the Config aggregator")
    args = parser.parse_args()
    try:
        session = boto3.Session(region_name=args.region)
        if not session.region_name:
            parser.error("Supply --region or configure an AWS service region")
        identity = session.client("sts").get_caller_identity()
        print(identity["Arn"], session.region_name, file=sys.stderr)
        counts = count_resources(session.client("organizations"), session.client("config"),
                                 args.aggregator)
    except ClientError as error:
        sys.exit(f"{error.operation_name} failed: {error.response['Error']['Code']}")
    except (BotoCoreError, ValueError, KeyError) as error:
        sys.exit(str(error))

    print("resourceType\tcount")
    for kind in TYPES:
        print(f"{kind}\t{counts[kind]}")


if __name__ == "__main__":
    main()
