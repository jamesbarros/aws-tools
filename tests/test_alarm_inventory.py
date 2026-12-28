"""Synthetic account snapshots and API responses. No AWS access."""
import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import boto3
from botocore.stub import Stubber

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from lib import aws_monitoring as aws
from collect_monitoring import Edges, collect

TOPIC = "arn:aws:sns:us-east-1:111111111111:alerts"


def snapshot():
    return dict(inventory="ecs-rds-v1", name="shared", account="111111111111", region="us-east-1",
                partition="aws", observed="today", gaps={}, ecs=[], databases=[], alarms=[], topics=[])


def alarm(**dims):
    return dict(AlarmName="CPU", AlarmArn="alarm", ActionsEnabled=False, StateValue="OK",
                Dimensions=[dict(Name=k, Value=v) for k, v in dims.items()], inputs=[], complex=False,
                actions={"ALARM": [TOPIC], "OK": ["arn:aws:lambda:us-east-1:111111111111:function:ok"]})


def run(tool, records, status=0):
    with tempfile.NamedTemporaryFile(mode="w") as file:
        for r in records:
            print(json.dumps(r), file=file)
        file.flush()
        p = subprocess.run([sys.executable, SCRIPTS / (tool + "_alarms.py"), file.name],
                           text=True, capture_output=True, timeout=10)
        assert p.returncode == status, p.stderr
        return list(csv.DictReader(io.StringIO(p.stdout), delimiter="\t")), p.stderr


class Reports(unittest.TestCase):
    def test_ecs_service_belongs_to_one_cluster(self):
        r = snapshot()
        edges = Edges(r["account"], r["region"], "aws")
        for name in ["east-PROD", "west-prod", "east-Non-Prod"]:
            cluster = ("ecs-cluster", name, name)
            edges.resource(cluster)
            edges.edge(("ecs-service", name+"/api", "api"), "belongs_to", cluster, "cluster")
        r.update(ecs=edges.rows, alarms=[alarm(ClusterName="east-PROD", ServiceName="api")],
                 topics=[dict(arn=TOPIC, subscribers=[dict(protocol="email", destination="test@example.org",
                                                            status="filtered", subscription="uid")])])
        rows, _ = run("ecs", [r])
        self.assertCountEqual([(x["resource"], x["status"]) for x in rows], [
            ("east-PROD", "no_dimension_match"), ("west-prod", "no_dimension_match"),
            ("west-prod/api", "no_dimension_match"), ("east-PROD/api", "filtered"),
            ("east-PROD/api", "non_sns")])
        route = next(x for x in rows if x["transition"] == "ALARM")
        self.assertEqual((route["enabled"], route["destination"]), ("False", "test@example.org"))

    def test_rds_standalone_and_cross_account_dependency(self):
        source = snapshot()
        source["name"] = "east-prod"
        source["ecs"] = [[["ecs-task-definition", "arn:aws:ecs:td", "app"], "references",
                          ["dns-endpoint", "db.example", "host"], "api.DB_HOST", ""]]
        r = snapshot()
        r["account"] = "222222222222"
        r["databases"] = [dict(name=n, arn=n, hosts=[n+".example"]) for n in ("db", "solo-Prod", "non-prod")]
        r["alarms"] = [alarm(DBInstanceIdentifier="db")]
        source["topics"] = [dict(arn=TOPIC, subscribers=[])]
        rows, _ = run("rds", [r, source])
        self.assertCountEqual([(x["resource"], x["status"]) for x in rows],
                              [("solo-Prod", "no_dimension_match"), ("db", "no_subscriptions"), ("db", "non_sns")])

    def test_denial_is_not_absence(self):
        r = snapshot()
        r.update(name="a-prod", databases=[dict(name="db", arn="db", hosts=[])], gaps={"alarms":"AccessDenied"})
        del r["alarms"]
        rows, err = run("rds", [r], 1)
        self.assertIn("AccessDenied", err)
        self.assertEqual(rows[0]["status"], "alarms_unknown")
        run("rds", [r, r], 2)
        run("rds", [], 2)

    @patch.dict(os.environ, {"AWS_EC2_METADATA_DISABLED":"true", "AWS_CONFIG_FILE":os.devnull,
                             "AWS_SHARED_CREDENTIALS_FILE":os.devnull}, clear=True)
    @patch("socket.socket.connect", side_effect=AssertionError("network"))
    def test_denied_topic_and_paged_subscribers(self, blocked):
        session = boto3.Session("fake", "fake", region_name="us-east-1")
        client = session.client("sns")
        gaps = {}
        with Stubber(client) as stub, patch.object(session, "client", return_value=client):
            stub.add_response("list_topics", {"Topics":[{"TopicArn":TOPIC+"2"}, {"TopicArn":TOPIC}]})
            stub.add_client_error("list_subscriptions_by_topic", "AuthorizationError",
                                  expected_params={"TopicArn":TOPIC+"2"})
            pending = dict(SubscriptionArn="PendingConfirmation", Protocol="https",
                           Endpoint="https://example.org/private?token=secret")
            stub.add_response("list_subscriptions_by_topic", dict(Subscriptions=[pending], NextToken="more"),
                              {"TopicArn":TOPIC})
            stub.add_response("list_subscriptions_by_topic", dict(Subscriptions=[
                dict(pending, Protocol="email", Endpoint="oncall@example.org")]),
                {"TopicArn":TOPIC, "NextToken":"more"})
            data, = aws.topics(session, detailed=True, gaps=gaps)
            stub.assert_no_pending_responses()
        self.assertIn(TOPIC+"2", gaps)
        self.assertEqual([(x["destination"], x["status"]) for x in data["subscribers"]],
                         [("example.org", "unconfirmed"), ("oncall@example.org", "unconfirmed")])
        self.assertNotIn("secret", json.dumps(data))

    def test_host_and_composite_from_aws_reader(self):
        from unittest.mock import Mock
        session = Mock()
        metric = dict(AlarmName="host 1", AlarmArn="one", StateValue="OK", ActionsEnabled=True,
                      Dimensions=[dict(Name="InstanceId", Value="i-123")])
        parent = dict(AlarmName="parent", AlarmArn="two", StateValue="ALARM", ActionsEnabled=True,
                      AlarmRule='ALARM("host 1") OR OK(other)', AlarmActions=[TOPIC])
        session.client.return_value.get_paginator.return_value.paginate.return_value = [
            dict(MetricAlarms=[metric], CompositeAlarms=[parent])]
        r = snapshot()
        edges = Edges(r["account"], r["region"], "aws")
        cluster = ("ecs-cluster", "a-prod", "a-prod")
        task = ("ecs-task", "task", "task")
        edges.resource(cluster)
        edges.edge(task, "belongs_to", cluster, "cluster")
        edges.edge(task, "runs_on", ("ec2-instance", "host", "i-123"), "instance")
        r.update(ecs=edges.rows, alarms=list(aws.alarms(session)))
        rows, _ = run("ecs", [r])
        self.assertEqual([(x["association"], x["status"]) for x in rows],
                         [("task_host", "no_alarm_action"), ("task_host_composite", "topic_unknown")])

    def test_collector_avoids_eks(self):
        from unittest.mock import Mock
        session = Mock()
        session.client.return_value.get_paginator.return_value.paginate.return_value = []
        with patch.object(sys, "stderr", io.StringIO()):
            row = collect(session, "111111111111", "a-prod", "us-east-1", "aws", {}, ecs_rds_only=True)
        self.assertEqual({c.args[0] for c in session.client.call_args_list}, {"ecs","rds","cloudwatch","sns"})
        self.assertEqual(row["gaps"], {})
        self.assertEqual(run("ecs", [row])[0], [])
