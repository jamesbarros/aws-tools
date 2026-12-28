"""Offline monitoring contract. Only synthetic inventory and stubbed AWS calls."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import boto3
from botocore.stub import Stubber
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from lib import aws_monitoring as aws
from check_monitoring import audit, validate
from collect_monitoring import member

POLICY = yaml.safe_load((ROOT / "config/monitoring.yaml").read_text())
ID = "111111111111"
ARN = f"arn:aws:ecs:us-east-1:{ID}:"
TOPIC = f"arn:aws:sns:us-east-1:{ID}:alerts"


def record():
    return dict(account=ID, name="shared", region="us-east-1", partition="aws", gaps={},
                capacity=[dict(cluster=ARN+"cluster/app-PROD", host="i-1")],
                pools=[dict(name="shared", arn="pool", members=["i-1", "i-2"])])


def alarm():
    return dict(AlarmName="High CPU", AlarmArn="alarm", Namespace="AWS/EC2", MetricName="CPUUtilization",
                Statistic="Average", Threshold=75, ComparisonOperator="GreaterThanThreshold",
                ActionsEnabled=True, EvaluationPeriods=1, Period=300, topics=[TOPIC], other_actions=0,
                Dimensions=[dict(Name="InstanceId", Value="i-1")], complex=False)


class Audit(unittest.TestCase):
    def test_policy_and_window(self):
        validate(POLICY)
        for change, expected in [({}, "PASS_EARLIER"), (dict(Threshold=80), "PASS"),
                                 (dict(Threshold=85), "THRESHOLD_MISMATCH"),
                                 (dict(Statistic="Maximum"), "REVIEW_WINDOW"),
                                 (dict(Period=60), "REVIEW_WINDOW"),
                                 (dict(ActionsEnabled=False), "DISABLED")]:
            r = record()
            r["alarms"] = [dict(alarm(), **change)]
            rows = [f for _, f in audit([r], POLICY)]
            self.assertEqual(len(rows), 4)  # includes idle pool member
            self.assertEqual(rows[0]["result"], expected)
            self.assertIn("High%20CPU", rows[0]["alarm_url"])
            self.assertEqual(rows[1]["result"], "NO_DIRECT_MATCH")

    def test_scope_and_partial(self):
        r = record()
        r["capacity"][0]["cluster"] = ARN+"cluster/test-non-Prod"
        self.assertFalse(list(audit([r], POLICY)))
        r.update(name="East-Prod", gaps={"alarms": "denied"})
        self.assertEqual([f["result"] for _, f in audit([r], POLICY)],
                         ["COLLECTION_GAP"] + ["UNVERIFIED"] * 4)

    def test_notifications_per_alarm(self):
        r = record()
        r["topics"] = [dict(arn=TOPIC, routes=[["pagerduty", "configured", "a"],
                                               ["email", "configured", "b"], ["slack", "filtered", "c"]])]
        r["alarms"] = [alarm(), dict(alarm(), MetricName="DiskReadOps", topics=[])]
        rows = [f for _, f in audit([r], POLICY) if "alarm" in f]
        self.assertEqual([f["slack"] for f in rows], ["UNKNOWN", "NO"])
        self.assertEqual(rows[1]["result"], "ADDITIONAL_ALERT")
        self.assertEqual(rows[0]["notifications_complete"], "NO")
        r["topics"][0]["routes"][2][1] = "configured"
        self.assertEqual(next(audit([r], POLICY))[1]["notifications_complete"], "YES")

    def test_cross_account_database_and_memory(self):
        r = record()
        r["ecs"] = [[["ecs-task-definition", ARN+"task-definition/orders-prod:1", "orders-prod:1"],
                     "references", ["dns-endpoint", "db.example", "db.example"], "DB_HOST", "orders"]]
        r["alarms"] = [dict(alarm(), Namespace="CWAgent", MetricName="mem_available_percent",
                            Threshold=20, ComparisonOperator="LessThanThreshold")]
        storage = dict(alarm(), Namespace="AWS/RDS", MetricName="FreeStorageSpace",
                       Threshold=20*2**30, ComparisonOperator="LessThanThreshold",
                       Dimensions=[dict(Name="DBInstanceIdentifier", Value="orders")])
        db = dict(account="222222222222", name="databases", gaps={}, region="us-east-1",
                  alarms=[storage], databases=[dict(arn="db", name="orders", engine="postgres",
                                                    gib=100, hosts=["DB.EXAMPLE"])])
        rows = [(s["account"], f["check"]) for s, f in audit([r, db], POLICY) if f["result"] == "PASS"]
        self.assertCountEqual(rows, [(ID, "memory_usage"), (db["account"], "storage_usage")])

    def test_eks_shared_cluster(self):
        r = record()
        prefix = f"k8s:arn:aws:eks:us-east-1:{ID}:cluster/demo/"
        pod = ["eks-pod", prefix+"p", "orders-prod/api"]
        node = ["eks-node", prefix+"n", "node"]
        r.update(capacity=[], eks=[[pod, "runs_on", node, "nodeName", ""],
                                    [node, "backed_by", ["ec2-instance", "ec2", "i-3"], "providerID", ""]])
        self.assertEqual([f["kind"] for _, f in audit([r], POLICY)], ["eks_ec2"]*2)


@patch.dict(os.environ, {"AWS_CONFIG_FILE": os.devnull, "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
                         "AWS_EC2_METADATA_DISABLED": "true"}, clear=True)
@patch("socket.socket.connect", side_effect=AssertionError("network"))
class Readers(unittest.TestCase):
    def test_redaction(self, blocked):
        session = boto3.Session("fake", "fake", region_name="us-east-1")
        client = session.client("sns")
        sub = TOPIC + ":id"
        with Stubber(client) as stub, patch.object(session, "client", return_value=client):
            stub.add_response("list_topics", {"Topics": [{"TopicArn": TOPIC}]})
            stub.add_response("list_subscriptions_by_topic", {"Subscriptions": [
                dict(SubscriptionArn=sub, Protocol="https", Endpoint="https://hooks.slack.com/secret")]},
                {"TopicArn": TOPIC})
            stub.add_response("get_subscription_attributes", {"Attributes": {}}, {"SubscriptionArn": sub})
            data = list(aws.topics(session))
            stub.assert_no_pending_responses()
        self.assertNotIn("secret", json.dumps(data))
        self.assertEqual(data[0]["routes"], [["slack", "configured", sub]])

    def test_wrong_assumed_identity(self, blocked):
        from unittest.mock import Mock
        root = Mock()
        root.client.return_value.assume_role.return_value = dict(
            Credentials=dict(AccessKeyId="fake", SecretAccessKey="fake", SessionToken="fake"))
        with patch("boto3.Session") as assumed:
            assumed.return_value.client.return_value.get_caller_identity.return_value = {"Account": ID}
            with self.assertRaises(RuntimeError):
                member(root, ID, "222222222222", "aws", "reader")

    def test_paged_alarms_and_composite(self, blocked):
        session = boto3.Session("fake", "fake", region_name="us-east-1")
        client = session.client("cloudwatch")
        params = {"AlarmTypes": ["MetricAlarm", "CompositeAlarm"]}
        with Stubber(client) as stub, patch.object(session, "client", return_value=client):
            stub.add_response("describe_alarms", dict(MetricAlarms=[dict(AlarmName="cpu",
                AlarmActions=[TOPIC, "arn:aws:autoscaling:demo"])], NextToken="more"), params)
            stub.add_response("describe_alarms", dict(CompositeAlarms=[dict(AlarmName="combined",
                AlarmRule="ALARM(cpu)")]), dict(params, NextToken="more"))
            first, second = aws.alarms(session)
            self.assertEqual(first["topics"], [TOPIC])
            self.assertEqual(first["other_actions"], 1)
            self.assertTrue(second["complex"])
            stub.assert_no_pending_responses()

    def test_org_collector_dispatches_verified_regions(self, blocked):
        from unittest.mock import Mock
        from io import StringIO
        import collect_monitoring as collector
        root = Mock(region_name="us-east-1")
        root.client.return_value.get_caller_identity.return_value = dict(
            Account=ID, Arn="arn:aws:iam::111111111111:user/test")
        root.client.return_value.get_paginator.return_value.paginate.return_value = [
            {"Accounts": [dict(Id=ID, Name="east-prod", State="ACTIVE"),
                          dict(Id="222222222222", Name="old", State="SUSPENDED")]}]
        root.client.return_value.describe_regions.return_value = dict(Regions=[
            {"RegionName": "us-east-1"}, {"RegionName": "us-west-2"}])
        with (patch.object(boto3, "Session", return_value=root),
              patch.object(collector, "collect", return_value={"gaps": {}}) as collect,
              patch.object(sys, "stdout", StringIO()), patch.object(sys, "stderr", StringIO()),
              patch.object(sys, "argv", ["collect", "--all", "--role", "reader",
                                         "--all-regions", "--skip-kubernetes"])):
            self.assertEqual(collector.main(), 0)
            self.assertEqual([c.args[1:4] for c in collect.call_args_list],
                             [(ID, "east-prod", "us-east-1"), (ID, "east-prod", "us-west-2")])

    def test_denied_alarms_keep_other_inventory(self, blocked):
        from collect_monitoring import collect
        from unittest.mock import Mock
        from io import StringIO
        from botocore.exceptions import ClientError
        session = Mock()
        session.client.return_value.get_paginator.return_value.paginate.return_value = []
        denied = ClientError({"Error": {"Code": "AccessDenied"}}, "DescribeAlarms")
        with patch.object(aws, "alarms", side_effect=denied), patch.object(sys, "stderr", StringIO()):
            row = collect(session, ID, "prod", "us-east-1", "aws", {})
        self.assertEqual(row["gaps"], {"alarms": "DescribeAlarms AccessDenied"})
        self.assertEqual(row["topics"], [])

    def test_account_denial_identifies_operation_without_message(self, blocked):
        from unittest.mock import Mock
        from io import StringIO
        from botocore.exceptions import ClientError
        import collect_monitoring as collector
        root = Mock(region_name="us-east-1")
        root.client.return_value.get_caller_identity.return_value = dict(
            Account=ID, Arn="arn:aws:iam::111111111111:user/test")
        root.client.return_value.get_paginator.return_value.paginate.return_value = [
            {"Accounts": [dict(Id="222222222222", Name="east-prod", State="ACTIVE")]}]
        root.client.return_value.assume_role.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "private detail"}}, "AssumeRole")
        with (patch.object(boto3, "Session", return_value=root),
              patch.object(sys, "stdout", StringIO()) as out, patch.object(sys, "stderr", StringIO()) as err,
              patch.object(sys, "argv", ["collect", "--all", "--role", "reader",
                                         "--all-regions", "--ecs-rds-only"])):
            self.assertEqual(collector.main(), 1)
            self.assertEqual(json.loads(out.getvalue())["gaps"], {"account":"AssumeRole AccessDenied"})
            self.assertNotIn("private detail", out.getvalue() + err.getvalue())
