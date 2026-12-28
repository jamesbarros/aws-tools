"""Exercise each CLI with modeled AWS responses and no credential lookup."""
import csv
import io
import os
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
    def enter_patch(self, manager):
        self.addCleanup(manager.stop)
        return manager.start()

    def setUp(self):
        self.enter_patch(patch.dict(os.environ, {
            "AWS_DEFAULT_REGION": REGION, "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_CONFIG_FILE": os.devnull, "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
            "AWS_ACCESS_KEY_ID": "fake", "AWS_SECRET_ACCESS_KEY": "fake",
        }, clear=True))
        self.enter_patch(patch("socket.socket.connect", side_effect=AssertionError("Unexpected network")))
        self.enter_patch(patch("subprocess.Popen", side_effect=AssertionError("Unexpected process")))
        self.session = boto3.Session()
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
        stdout, stderr = io.StringIO(), io.StringIO()
        self.client_regions = {}

        def stub_client(session, name):
            # Keep real Boto3 session construction and region resolution.
            self.client_regions[name] = session.region_name
            return self.clients[name]

        try:
            with (patch.object(boto3.Session, "client", stub_client),
                  patch.object(sys, "argv", [script, *options]),
                  patch.object(sys, "stdout", stdout), patch.object(sys, "stderr", stderr)):
                runpy.run_path(script, run_name="__main__")
        finally:
            self.output = stdout.getvalue()
            self.diagnostics = stderr.getvalue()
            for stub in self.stubs.values():
                stub.assert_no_pending_responses()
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
        def app(name, host, db):
            return dict(name=name, environment=[
                dict(name="DB_HOST", value=host), dict(name="DB_NAME", value=db),
                dict(name="PASSWORD", value="neverprint")])

        running = [app("api", "Writer.Example", "orders"),
                   app("worker", "writer.example", "jobs"),
                   app("audit", "audit.example", "history")]
        desired = [app("api", "next.example", "orders_v2")]
        for td, containers in ((old, running), (new, desired)):
            self.add("ecs", "describe_task_definition",
                     {"taskDefinition": {"containerDefinitions": containers}},
                     {"taskDefinition": td})
        self.add("autoscaling", "describe_auto_scaling_instances", {"AutoScalingInstances": []})
        self.invoke("ecs")
        links = {(r["source_id"], r["target_id"]) for r in self.rows}
        self.assertIn((service, new), links)
        self.assertIn((task, old), links)
        self.assertIn((task, service), links)
        self.assertNotIn((task, new), links)
        self.assertCountEqual(
            [(r["source_id"], r["evidence"], r["target_id"], r["qualifier"])
             for r in self.rows if r["target_type"] == "dns-endpoint"],
            [(old, "api.DB_HOST", "writer.example", "orders"),
             (old, "worker.DB_HOST", "writer.example", "jobs"),
             (old, "audit.DB_HOST", "audit.example", "history"),
             (new, "api.DB_HOST", "next.example", "orders_v2")])
        self.assertNotIn("neverprint", self.diagnostics)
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
                                  dict(name="DB_NAME", value="tickets"),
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
        self.assertCountEqual(
            [(r["source_type"], r["target_id"], r["qualifier"]) for r in self.rows
             if r["target_type"] == "dns-endpoint"],
            [("eks-pod", "writer.example", "tickets"), ("eks-replicaset", "writer.example", "tickets")])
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
        self.clients["eks"] = self.session.client("eks")
        command.return_value.returncode = 1
        with self.assertRaisesRegex(SystemExit, "kubectl config view failed"):
            self.invoke("eks", "--context", "broken")

    def test_explicit_region_overrides_configured_region(self):
        self.add("rds", "describe_db_clusters", {"DBClusters": []})
        self.add("rds", "describe_db_instances", {"DBInstances": [
            dict(DBInstanceArn=f"arn:aws:rds:us-west-2:{ACCOUNT}:db:one", DBInstanceIdentifier="one")]})
        self.invoke("rds", "--region", "us-west-2")
        self.assertEqual(self.client_regions, {"sts": "us-west-2", "rds": "us-west-2"})
        self.assertEqual([row["region"] for row in self.rows], ["us-west-2"])

    def test_empty_inventory_succeeds(self):
        self.add("rds", "describe_db_clusters", {"DBClusters": []})
        self.add("rds", "describe_db_instances", {"DBInstances": []})
        self.invoke("rds")
        self.assertTrue(self.output.startswith("record_type\t"))
        self.assertEqual(self.rows, [])
        self.assertEqual(self.client_regions["rds"], REGION)

    def test_permission_denied_after_identity_check(self):
        self.add("rds", "describe_db_clusters", {"DBClusters": []})
        self.stubs["rds"].add_client_error("describe_db_instances", "AccessDenied",
                                            service_message="neverprint", http_status_code=403)
        with self.assertRaisesRegex(SystemExit, "DescribeDBInstances failed: AccessDenied"):
            self.invoke("rds")
        self.assertIn(ACCOUNT, self.diagnostics)
        self.assertIn(REGION, self.diagnostics)
        self.assertNotIn("neverprint", self.output + self.diagnostics)

    def test_denied_second_page_invalidates_partial_output(self):
        first = dict(DBClusterIdentifier="first", DBClusterArn=f"arn:aws:rds:{REGION}:{ACCOUNT}:cluster:first")
        self.add("rds", "describe_db_clusters", {"DBClusters": [first], "Marker": "more"})
        self.stubs["rds"].add_client_error("describe_db_clusters", "AccessDenied", http_status_code=403,
                                            expected_params={"Marker": "more"})
        with self.assertRaisesRegex(SystemExit, "DescribeDBClusters failed: AccessDenied"):
            self.invoke("rds")
        self.assertIn("cluster:first", self.output)

    @patch("subprocess.run")
    def test_workload_read_fails_after_context_check(self, command):
        from subprocess import CompletedProcess
        self.eks_cluster()

        def respond(argv, **kwargs):
            if argv[3] == "config":
                return CompletedProcess(argv, 0, '{"clusters":[{"cluster":{"server":"https://demo"}}]}')
            if argv[4] == "pods":
                # A valid empty payload must never mask a failed command.
                return CompletedProcess(argv, 1, '{"items":[]}', "Forbidden")
            return CompletedProcess(argv, 0, '{"items":[]}')

        command.side_effect = respond
        with self.assertRaisesRegex(SystemExit, "kubectl get pods failed for demo"):
            self.invoke("eks", "--context", "demo")
        self.assertIn("cluster/demo", self.output)

    def test_ecs_override_and_log_group(self):
        from combine_resources import combine
        base = f"arn:aws:ecs:{REGION}:{ACCOUNT}:"
        host = "primary.abc.us-east-1.rds.amazonaws.com"
        old = "old.abc.us-east-1.rds.amazonaws.com"
        td = base + "task-definition/api:4"
        self.add("ecs", "list_clusters", {"clusterArns": [base+"cluster/c"]})
        self.add("ecs", "describe_clusters", {"clusters": [{}]})
        self.add("ecs", "list_services", {"serviceArns": []})
        self.add("ecs", "list_tasks", {"taskArns": [base+"task/c/t"]})
        changes = dict(name="api", environment=[dict(name="DB_HOST", value=host)])
        self.add("ecs", "describe_tasks", {"tasks": [dict(taskDefinitionArn=td,
                 overrides=dict(containerOverrides=[changes]), launchType="FARGATE")]})
        logging = dict(logDriver="awslogs", options={"awslogs-group": "/ecs/orders",
                       "awslogs-region": "us-west-2", "awslogs-stream-prefix": "demo"})
        app = dict(name="api", logConfiguration=logging, environment=[
            dict(name="DB_HOST", value=old), dict(name="DB_NAME", value="orders"),
            dict(name="CUSTOM", value=f"jdbc:postgresql://u:neverprint@{host}:5432/db?password=neverprint")])
        self.add("ecs", "describe_task_definition", {"taskDefinition": {"containerDefinitions": [app]}})
        self.invoke("ecs")
        self.assertNotIn("neverprint", self.output + self.diagnostics)
        rows = list(combine(self.rows))
        self.assertCountEqual([(r["endpoint"], r["database"]) for r in rows],
                              [(host, "orders"), (host, "db")])
        self.assertEqual(rows[0]["compute"], "FARGATE")
        self.assertEqual(rows[0]["stream_prefix"], "demo")
        self.assertEqual(rows[0]["log_group_arn"], f"arn:aws:logs:us-west-2:{ACCOUNT}:log-group:/ecs/orders")

    def test_logs_metadata(self):
        arn = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/host"
        self.add("logs", "describe_log_groups", {"logGroups": [
            dict(logGroupName="/host", arn=arn+":*", retentionInDays=14)]})
        self.add("logs", "describe_log_streams", {"logStreams": [
            dict(logStreamName="system/i-12345678", lastEventTimestamp=1000)]}, {"logGroupName": "/host"})
        self.invoke("log", "--streams", "/host")
        retention, stream, host = self.rows
        self.assertEqual((retention["source_id"], retention["target_id"]), (arn, "14"))
        self.assertEqual(stream["qualifier"], "1970-01-01T00:00:01+00:00")
        self.assertEqual(host["source_name"], "i-12345678")
        self.assertEqual(host["relationship"], "possible_log_group")

    def test_rds_export_configuration(self):
        self.add("rds", "describe_db_clusters", {"DBClusters": []})
        self.add("rds", "describe_db_instances", {"DBInstances": [
            dict(DBInstanceArn="instance", DBInstanceIdentifier="db",
                 EnabledCloudwatchLogsExports=["postgresql"])]})
        self.invoke("rds")
        self.assertEqual(self.rows[-1]["target_name"], "/aws/rds/instance/db/postgresql")
