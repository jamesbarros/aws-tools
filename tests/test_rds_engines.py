"""Offline engine inventory using synthetic snapshots only."""
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from _aws_monitoring import databases


def report(record, *args):
    with tempfile.NamedTemporaryFile(mode="w") as f:
        json.dump(dict(inventory="ecs-rds-v1", account="111111111111", name="shared",
                       region="us-east-1", ecs=[], **record), f)
        f.flush()
        p = subprocess.run([sys.executable, SCRIPTS / "rds_engines.py", f.name, *args],
                           text=True, capture_output=True, timeout=10)
        return p, list(csv.DictReader(io.StringIO(p.stdout), delimiter="\t"))


class Engines(unittest.TestCase):
    def test_old_snapshot_distinguishes_multi_az_and_counts_aurora_once(self):
        dbs = [dict(name=n, arn=n, hosts=[], cluster=c, engine=e) for n, c, e in [
            ("first","a-prod","aurora-postgresql"), ("second","a-prod","aurora-postgresql"),
            ("third","b-PROD","postgres"), ("fourth","c-non-prod","aurora-mysql"),
            ("other-prod",None,"docdb")]]
        data = dict(databases=dbs, gaps={})
        p, rows = report(data)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Older snapshot", p.stderr)
        self.assertIn("Distinct Aurora clusters=1", p.stderr)
        self.assertEqual([r["family"] for r in rows], ["Aurora","Aurora","RDS","Other/unknown"])
        self.assertEqual(len(report(data, "--all")[1]), 5)

    def test_cluster_without_instance(self):
        session = Mock()
        session.client.return_value.get_paginator.return_value.paginate.side_effect = [
            [{"DBClusters":[dict(DBClusterIdentifier="empty-prod", Engine="aurora-mysql")]}],
            [{"DBInstances":[]}]]
        clusters = []
        dbs = list(databases(session, clusters))
        p, rows = report(dict(databases=dbs, db_clusters=clusters, gaps={}))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(rows[0]["instance"], "")
        self.assertIn("Aurora=0", p.stderr)
        self.assertIn("Distinct Aurora clusters=1", p.stderr)

    def test_denied_read(self):
        p, rows = report(dict(gaps={"databases":"AccessDenied"}))
        self.assertEqual(p.returncode, 1)
        self.assertIn("AccessDenied", p.stderr)
        self.assertEqual(rows, [])
