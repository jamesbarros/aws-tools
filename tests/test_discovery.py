"""Exercise each CLI with modeled AWS responses and no credential lookup."""
import csv
import io
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch

import boto3
from botocore.stub import Stubber

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
ACCOUNT = "000000000001"
REGION = "us-east-1"
USER = f"arn:aws:iam::{ACCOUNT}:user/demo"


class Discovery(unittest.TestCase):
    def setUp(self):
        self.session = boto3.Session("fake", "fake", region_name=REGION)
        self.clients = {}
        self.stubs = {}
        self.add("sts", "get_caller_identity", {"Account": ACCOUNT, "Arn": USER})

    def add(self, service, action, response, expected=None):
        if service not in self.clients:
            self.clients[service] = self.session.client(service)
            self.stubs[service] = Stubber(self.clients[service])
            self.stubs[service].activate()
        self.stubs[service].add_response(action, response, expected)

    def invoke(self, service, *options):
        script = str(SCRIPTS / (service + "_resources.py"))
        output = io.StringIO()
        with (patch("boto3.Session", return_value=self.session),
              patch.object(self.session, "client", side_effect=self.clients.__getitem__),
              patch.object(sys, "argv", [script, *options]),
              patch.object(sys, "stdout", output), patch.object(sys, "stderr", io.StringIO())):
            runpy.run_path(script, run_name="__main__")
        for stub in self.stubs.values():
            stub.assert_no_pending_responses()
        self.output = output.getvalue()
        self.rows = list(csv.DictReader(io.StringIO(self.output), delimiter="\t"))
        for row in self.rows:
            self.assertEqual(row["account_id"], ACCOUNT)
            self.assertNotIn(None, row.values())
            self.assertNotIn(None, row)

    def test_account_mismatch(self):
        with self.assertRaisesRegex(SystemExit, "Unexpected AWS account"):
            self.invoke("rds", "--expect-account", "000000000002")

    def test_rds(self):
        prefix = f"arn:aws:rds:{REGION}:{ACCOUNT}:"
        self.add("rds", "describe_db_clusters", {"DBClusters": [], "Marker": "more"})
        self.add("rds", "describe_db_clusters", {"DBClusters": [
            dict(DBClusterArn=prefix+"cluster:demo", DBClusterIdentifier="demo",
                 Endpoint="WRITER.example.", ReaderEndpoint="reader.example")]})
        self.add("rds", "describe_db_instances", {"DBInstances": [
            dict(DBInstanceArn=prefix+"db:one", DBInstanceIdentifier="one",
                 DBClusterIdentifier="demo", Endpoint={"Address": "one.example"})]})
        self.invoke("rds")
        self.assertEqual([r["target_id"] for r in self.rows if r["relationship"] == "exposes"],
                         ["writer.example", "reader.example", "one.example"])
        self.assertIn("member_of", self.output)

    def test_rolling_service(self):
        base = f"arn:aws:ecs:{REGION}:{ACCOUNT}:"
        cluster, service, task = [base+x for x in ("cluster/c", "service/c/api", "task/c/t")]
        old, new = [base+"task-definition/api:"+v for v in ("1", "2")]
        self.add("ecs", "list_clusters", {"clusterArns": [cluster]})
        self.add("ecs", "describe_clusters", {"clusters": [{}]})
        self.add("ecs", "list_services", {"serviceArns": [service]})
        self.add("ecs", "describe_services", {"services": [dict(serviceName="api", taskDefinition=new)]})
        self.add("ecs", "list_tasks", {"taskArns": [task]})
        self.add("ecs", "describe_tasks", {"tasks": [
            dict(taskDefinitionArn=old, group="service:api", containerInstanceArn="ci")]})
        self.add("ecs", "describe_container_instances", {"containerInstances": [{"ec2InstanceId": "i-01"}]})
        for td in (old, new):
            container = dict(name="app", environment=[dict(name=k, value=v) for k, v in
                [("DB_HOST", "Writer.Example"), ("DB_NAME", "orders"), ("PASSWORD", "neverprint")]])
            self.add("ecs", "describe_task_definition", {"taskDefinition": {"containerDefinitions": [container]}},
                     {"taskDefinition": td})
        self.add("autoscaling", "describe_auto_scaling_instances", {"AutoScalingInstances": []})
        self.invoke("ecs")
        links = {(r["source_id"], r["target_id"]) for r in self.rows}
        self.assertIn((service, new), links)
        self.assertIn((task, old), links)
        self.assertIn((task, service), links)
        self.assertIn((old, "writer.example"), links)
        self.assertNotIn("neverprint", self.output)
        self.assertIn("i-01", self.output)

    def eks_cluster(self):
        self.add("eks", "list_clusters", {"clusters": ["demo"]})
        self.add("eks", "describe_cluster", {"cluster": dict(endpoint="https://demo",
                  arn=f"arn:aws:eks:{REGION}:{ACCOUNT}:cluster/demo")})

    @patch("subprocess.run")
    def test_wrong_context(self, command):
        self.eks_cluster()
        command.return_value.returncode = 0
        command.return_value.stdout = '{"clusters":[{"cluster":{"server":"https://other"}}]}'
        with self.assertRaisesRegex(SystemExit, "matching"):
            self.invoke("eks", "--context", "wrong")
        command.assert_called_once()

    @patch("subprocess.run")
    def test_eks(self, command):
        import json
        from subprocess import CompletedProcess

        self.eks_cluster()
        owner = dict(kind="ReplicaSet", name="rs", uid="uid-rs")
        meta = dict(uid="p", name="pod", namespace="ns", ownerReferences=[owner])
        c = dict(name="app", env=[dict(name="DB_HOST", value="WRITER.example"),
                                  dict(name="PGPASSWORD", value="neverprint"),
                                  dict(name="KEY", valueFrom=dict(secretKeyRef=dict(name="key")))])
        objects = {
            "nodes": [dict(kind="Node", metadata=dict(uid="n", name="worker"),
                           spec=dict(providerID="aws:///us-east-1a/i-abc"))],
            "pods": [dict(kind="Pod", metadata=meta, spec=dict(nodeName="worker", containers=[c]))],
            "replicasets": [dict(kind="ReplicaSet", metadata=dict(uid="uid-rs", namespace="ns", name="rs"),
                                 spec=dict(template=dict(spec=dict(containers=[c]))))]
        }

        def fake(argv, **options):
            self.assertEqual(argv[:3], ["kubectl", "--context", "demo"])
            if argv[3] == "config":
                body = dict(clusters=[dict(cluster=dict(server="https://demo"))])
            else:
                self.assertNotIn(argv[4], ("secrets", "configmaps"))
                body = dict(items=objects.get(argv[4], []))
            return CompletedProcess(argv, 0, json.dumps(body))

        command.side_effect = fake
        self.invoke("eks", "--context", "demo")
        self.assertIn("writer.example", self.output)
        self.assertIn("eks-secret", self.output)
        self.assertNotIn("neverprint", self.output)
        self.assertIn("i-abc", self.output)
        self.assertTrue(any(r["relationship"] == "owned_by" and r["target_id"].endswith("/uid-rs")
                            for r in self.rows))

    def test_denied_identity(self):
        self.stubs["sts"].deactivate()
        self.stubs["sts"] = Stubber(self.clients["sts"])
        self.stubs["sts"].add_client_error("get_caller_identity", "ExpiredToken")
        self.stubs["sts"].activate()
        with self.assertRaisesRegex(SystemExit, "ExpiredToken"):
            self.invoke("rds")

    def test_ecs_partial_api_failure(self):
        self.add("ecs", "list_clusters", {"clusterArns": ["example"]})
        self.add("ecs", "describe_clusters", {"failures": [{"reason": "MISSING"}]})
        with self.assertRaisesRegex(SystemExit, "MISSING"):
            self.invoke("ecs")

    def test_fargate_network(self):
        self.add("ecs", "list_clusters", {"clusterArns": ["cluster"]})
        self.add("ecs", "describe_clusters", {"clusters": [{}]})
        self.add("ecs", "list_services", {"serviceArns": []})
        self.add("ecs", "list_tasks", {"taskArns": ["task"]})
        attachment = dict(details=[dict(name="networkInterfaceId", value="eni-01")])
        self.add("ecs", "describe_tasks", {"tasks": [
            dict(taskDefinitionArn="definition:3", attachments=[attachment], launchType="FARGATE")]})
        self.add("ecs", "describe_task_definition", {"taskDefinition": {"containerDefinitions": []}})
        self.add("ec2", "describe_network_interfaces", {"NetworkInterfaces": [
            dict(SubnetId="subnet-01", Groups=[dict(GroupId="sg-01")])]})
        self.invoke("ecs")
        for value in ["FARGATE", "eni-01", "sg-01", "subnet-01"]:
            self.assertIn(value, self.output)

    @patch("subprocess.run")
    def test_kubectl_failure(self, command):
        self.eks_cluster()
        command.return_value.returncode = 1
        with self.assertRaisesRegex(SystemExit, "kubectl config view failed"):
            self.invoke("eks", "--context", "broken")
