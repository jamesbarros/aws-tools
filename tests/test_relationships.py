"""Offline regression cases for shared databases and log visibility."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from combine_resources import combine
from grafana_log_refs import compare
from _rds_refs import reference


def edge(src, rel, kind, dst, evidence="", db=""):
    return dict(source_id=src, source_type="ecs-task", relationship=rel, target_type=kind,
                target_id=dst, evidence=evidence, qualifier=db, observed_at="today",
                account_id="111111111111", region="us-east-1")


class Relationships(unittest.TestCase):
    def test_endpoints(self):
        host = "db.abc.us-east-1.rds.amazonaws.com"
        for value in (host.upper(), host+".", host+":5432"):
            self.assertEqual(reference(value), (host, ""))
        for value in (host+".example.org", "postgres://"+host+"@bad.invalid/db",
                      "postgres://[bad", host+":bad", "not a URL"):
            self.assertIsNone(reference(value))

    def test_cross_account_shared_cluster(self):
        cluster = "arn:aws:rds:us-west-2:222222222222:cluster:orders"
        rows = [edge("task", "belongs_to", "ecs-service", "arn:service/app"),
                edge("arn:service/app", "belongs_to", "ecs-cluster", "cluster"),
                edge("task", "runs_on", "ec2-instance", "i-host"),
                edge("task", "uses", "ecs-task-definition", "td"),
                edge("td", "logging", "log-driver", "awslogs", "api"),
                edge("td", "references", "dns-endpoint", "shared", "api.DB_HOST", "orders"),
                edge("td", "references", "dns-endpoint", "unknown", "api.PGHOST", "missing"),
                edge(cluster, "exposes", "dns-endpoint", "shared"),
                edge(cluster, "expected_log_group", "log-group", "logs"),
                edge("one", "member_of", "rds-cluster", cluster),
                edge("two", "member_of", "rds-cluster", cluster)]
        result = list(combine(reversed(rows)))
        self.assertEqual(result[-1]["match"], "cluster_member")
        self.assertCountEqual([r.get("rds_arn") for r in result], [None, "one", "two"])
        self.assertEqual(result[0]["match"], "unresolved")
        self.assertEqual(result[1]["rds_log_groups"], "logs")
        self.assertEqual(result[1]["compute"], "i-host")
        self.assertEqual(result[1]["cluster"], "cluster")
        self.assertEqual(result[1]["database"], "orders")

    def test_grafana_exact_arn_only(self):
        group = "arn:aws:logs:us-east-1:111111111111:log-group:/app"
        other = group.replace("111111111111", "222222222222")
        rows = [edge("td", "writes_to", "log-group", a) for a in (group, other)]
        rows.append(dict(edge(group, "retention_days", "days", "7"), source_type="log-group"))
        query = dict(logGroups=[{"arn": group+":*"}], expression="neverprint")
        data = {"/api/datasources": [dict(orgId=1, uid="cw", name="reader", type="cloudwatch", isDefault=True)],
                "/api/search?type=dash-db&limit=500&page=1": [{"uid": "a"}],
                "/api/search?type=dash-db&limit=500&page=2": [],
                "/api/dashboards/uid/a": {"dashboard": {"panels": [
                    dict(id=3, datasource={"uid": "cw"}, targets=[query])]}},
                "/api/v1/provisioning/alert-rules": [dict(uid="b", isPaused=True,
                    data=[dict(datasourceUid="cw", model=query)])]}
        result = list(compare(rows, data.__getitem__))
        self.assertEqual([r[2] for r in result], ["dashboard", "paused_rule", "no_exact_reference"])
        self.assertEqual(result[-1][:2], (other, "unverified"))
        self.assertEqual(result[0][1], "observed")
        self.assertNotIn("neverprint", str(result))

    def test_repeated_headers_and_unlinked_database(self):
        import csv
        import tempfile
        from combine_resources import HEADER, read
        with tempfile.NamedTemporaryFile(mode="w") as f:
            writer = csv.DictWriter(f, HEADER, delimiter="\t")
            writer.writeheader()
            writer.writerow(edge("task", "uses", "ecs-task-definition", "td"))
            for name in ("api", "api.worker"):
                writer.writerow(edge("td", "logging", "log-driver", "awslogs", name))
            writer.writerow(edge("td", "references", "dns-endpoint", "db", "api.worker.DB_HOST"))
            writer.writeheader()
            for host in ("db", "other"):
                writer.writerow(dict(edge(host, "exposes", "dns-endpoint", host), source_type="rds-instance"))
            f.flush()
            result = list(combine(read([f.name])))
        self.assertEqual([r["match"] for r in result], ["no_endpoint_observed", "endpoint", "no_ecs_match"])
        self.assertEqual(result[1]["container"], "api.worker")
