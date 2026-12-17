"""Synthetic organization and Config pages. No AWS login or network."""
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

import boto3
from botocore.stub import Stubber

from scripts import production_counts as report


@patch.dict(os.environ, {"AWS_CONFIG_FILE": os.devnull, "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
                         "AWS_EC2_METADATA_DISABLED": "true"}, clear=True)
class Counts(unittest.TestCase):
    def test_account_filter(self):
        self.assertTrue(report.production_name("Retail-PrOd-east"))
        self.assertFalse(report.production_name("Retail-NoN-PrOd"))
        self.assertFalse(report.production_name("prod"))

    def test_resource_filter(self):
        self.assertFalse(report.production_resource({"resourceName": "api-NoN-PrOd"}))
        self.assertFalse(report.production_resource({"tags": {"Name": "web-non-PROD"}}))
        self.assertFalse(report.production_resource({"tags": [{"key": "Name", "value": "non-prod"}]}))
        self.assertTrue(report.production_resource({"tags": {"Name": "Web-PROD"}}))
        self.assertFalse(report.production_resource({"tags": {"Other": "web-prod"}}))
        self.assertFalse(report.production_resource({"resourceName": None}))

    @patch("botocore.httpsession.URLLib3Session.send", side_effect=AssertionError("network"))
    def test_cli(self, blocked):
        for deny in (False, True):
            with self.subTest(second_page_denied=deny):
                self.exercise(deny)

    def exercise(self, deny):
        session = boto3.Session("fake", "fake", region_name="us-west-2")
        clients = {s: session.client(s) for s in ("sts", "organizations", "config")}
        prod, other = "000000000001", "000000000002"
        ec2, rds = "AWS::EC2::Instance", "AWS::RDS::DBInstance"

        def row(account, kind, **fields):
            return json.dumps(dict(accountId=account, resourceType=kind, **fields))

        name = "demo" if deny else "aws-controltower-ConfigAggregatorForOrganizations"
        argv = ["production_counts.py"]
        if deny:
            argv.extend(["--aggregator", "demo", "--region", "us-west-2"])
        out, err = io.StringIO(), io.StringIO()
        with (Stubber(clients["sts"]) as sts,
              Stubber(clients["organizations"]) as org, Stubber(clients["config"]) as config,
              patch.dict(os.environ, {"AWS_DEFAULT_REGION": "us-west-2"}),
              patch.object(boto3.Session, "client", side_effect=clients.__getitem__),
              patch.object(sys, "argv", argv),
              patch.object(sys, "stdout", out), patch.object(sys, "stderr", err)):
            sts.add_response("get_caller_identity", {"Arn": f"arn:aws:iam::{prod}:user/demo"})
            org.add_response("list_accounts", {"Accounts": [], "NextToken": "next"})
            org.add_response("list_accounts", {"Accounts": [
                dict(Id=prod, Name="Apps-PROD"), dict(Id=other, Name="apps-Non-Prod")]},
                {"NextToken": "next"})
            config.add_response("describe_configuration_aggregators", {"ConfigurationAggregators": [
                {"ConfigurationAggregatorName": name, "OrganizationAggregationSource": {
                    "RoleArn": f"arn:aws:iam::{prod}:role/demo", "AllAwsRegions": True}}]},
                {"ConfigurationAggregatorNames": [name]})
            params = dict(ConfigurationAggregatorName=name, Expression=report.QUERY, MaxResults=100)
            config.add_response("select_aggregate_resource_config", {"NextToken": "more", "Results": [
                row(prod, ec2), row(prod, ec2, resourceName="both-prod"), row(other, ec2),
                row(other, ec2, resourceName="web-non-prod")]}, params)
            params = dict(params, NextToken="more")
            if deny:
                config.add_client_error("select_aggregate_resource_config", "AccessDenied",
                                        expected_params=params)
                with self.assertRaisesRegex(SystemExit, "AccessDenied"):
                    report.main()
                self.assertEqual(out.getvalue(), "")
            else:
                config.add_response("select_aggregate_resource_config", {"Results": [
                    row(other, rds, resourceName="db-PrOd"),
                    row(other, ec2, tags=[dict(key="Name", value="worker-prod")])]}, params)
                report.main()
                lines = out.getvalue().splitlines()
                self.assertEqual(lines[0], "resourceType\tcount")
                counts = dict(line.split("\t") for line in lines[1:])
                self.assertEqual(len(counts), 11)
                self.assertEqual(counts[ec2], "3")
                self.assertEqual(counts[rds], "1")
                self.assertEqual(sum(map(int, counts.values())), 4)
            for stub in (sts, org, config):
                stub.assert_no_pending_responses()

    def test_refuse_missing_or_incomplete_scope(self):
        from unittest.mock import Mock
        config = Mock()
        for entries in ([], [{"ConfigurationAggregatorName": "demo"}],
                        [{"ConfigurationAggregatorName": "demo",
                          "OrganizationAggregationSource": {"AllAwsRegions": False}}]):
            config.describe_configuration_aggregators.return_value = {"ConfigurationAggregators": entries}
            with self.assertRaises(ValueError):
                report.check_coverage(config, "demo")
