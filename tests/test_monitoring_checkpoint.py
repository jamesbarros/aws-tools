"""Synthetic checkpoint contract: preserve scope and evidence, never call live AWS."""
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError, NoCredentialsError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from collect_monitoring import collect
from lib import aws_monitoring, monitoring_checkpoint as checkpoint
from lib.monitoring_auth import RegionalSession, authentication_error
from lib.snapshot import load

SOURCE = "111111111111"
OTHER = "222222222222"
THIRD = "333333333333"
EAST, WEST = "us-east-1", "us-west-2"
IDENTITY = {"Account": SOURCE, "Arn": f"arn:aws:sts::{SOURCE}:assumed-role/reader/session-a"}


def error(code, operation="DescribeAlarms"):
    return ClientError({"Error": {"Code": code, "Message": "synthetic-private-secret"}}, operation)


def evidence(session, account, name, region, partition, contexts, **kwargs):
    return dict(account=account, name=name, region=region, partition=partition, observed="today",
                inventory="ecs-rds-v1", databases=[], ecs=[], alarms=[], topics=[], gaps={})


@patch.dict(os.environ, {"AWS_CONFIG_FILE": os.devnull, "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
                        "AWS_EC2_METADATA_DISABLED": "true"}, clear=True)
@patch("socket.socket.connect", side_effect=AssertionError("unexpected network"))
class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "audit"
        self.root = Mock(region_name=EAST)
        self.root.client.return_value.get_caller_identity.return_value = IDENTITY
        self.args = Namespace(checkpoint_dir=self.directory, resume=False, all=True, role="readonly",
                              region=[EAST, WEST], ecs_rds_only=True, skip_kubernetes=False)
        self.accounts = {SOURCE: "alpha", OTHER: "beta"}
        self.reader = Mock(side_effect=evidence)

    def run_scan(self, member=None):
        out, err = StringIO(), StringIO()
        with (patch.object(checkpoint.boto3, "Session", return_value=self.root),
              patch.object(checkpoint, "active_accounts", return_value=self.accounts) as accounts,
              patch.object(checkpoint, "member", side_effect=member or (lambda *args: self.root)),
              redirect_stdout(out), redirect_stderr(err)):
            rc = checkpoint.run_checkpoint(self.args, {}, self.reader)
        self.assertNotIn("synthetic-private-secret", out.getvalue() + err.getvalue())
        self.rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.stderr = err.getvalue()
        self.status = json.loads((self.directory / "status.json").read_text())
        return rc, accounts

    def test_expired_source_pauses_and_resume_skips_completed_work(self, blocked):
        def read(*args, **kwargs):
            if args[1] == SOURCE and args[3] == WEST:
                self.root.client.return_value.get_caller_identity.side_effect = error("ExpiredToken", "GetCallerIdentity")
                raise error("ExpiredToken")
            return evidence(*args, **kwargs)
        self.reader.side_effect = read
        rc, _ = self.run_scan()
        self.assertEqual(rc, 3)
        self.assertEqual(self.status["phase"], "paused")
        self.assertEqual(self.status["accounts"][SOURCE]["complete"], [EAST])
        self.assertEqual(self.status["accounts"][OTHER]["pending"], [EAST, WEST])
        self.assertIn("AUTHENTICATION", self.stderr)
        self.assertEqual([(r["account"], r["region"]) for r in self.rows],
                         [(SOURCE, EAST), (SOURCE, "*"), (OTHER, "*")])
        old = json.loads((self.directory / (SOURCE + ".json")).read_text())["attempts"][EAST]
        self.root.client.return_value.get_caller_identity.side_effect = None
        self.root.client.return_value.get_caller_identity.return_value = dict(
            IDENTITY, Arn=IDENTITY["Arn"].replace("session-a", "session-b"))
        self.args.resume = True
        self.reader.reset_mock(side_effect=True)
        self.reader.side_effect = evidence
        rc, accounts = self.run_scan()
        self.assertEqual(rc, 0)
        accounts.assert_not_called()
        self.assertEqual(self.status["complete_accounts"], 2)
        self.assertEqual([(c.args[1], c.args[3]) for c in self.reader.call_args_list],
                         [(SOURCE, WEST), (OTHER, EAST), (OTHER, WEST)])
        self.assertEqual(json.loads((self.directory / (SOURCE + ".json")).read_text())["attempts"][EAST], old)
        path = self.directory / "snapshot.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in self.rows))
        records = load([path], ("databases", "ecs", "alarms", "topics"), "ecs-rds-v1")
        self.assertEqual(len(records), 4)
        self.assertTrue(all(not r["gaps"] for r in records))

    def test_member_expiry_reassumes_once_and_keeps_provider(self, blocked):
        sessions = [Mock(), Mock(), Mock()]
        self.accounts = {OTHER: "beta"}
        self.reader.side_effect = [error("ExpiredTokenException"), evidence(sessions[1], OTHER, "beta", EAST, "aws", {}),
                                   evidence(sessions[2], OTHER, "beta", WEST, "aws", {})]
        calls = iter(sessions)
        rc, _ = self.run_scan(lambda *args: next(calls))
        self.assertEqual(rc, 0)
        self.assertEqual(self.reader.call_count, 3)
        first, second, third = [c.args[0] for c in self.reader.call_args_list]
        self.assertIs(first.session, sessions[0])
        self.assertIs(second.session, sessions[1])
        self.assertIs(third.session, sessions[2])
        first.client("cloudwatch")
        sessions[0].client.assert_called_once_with("cloudwatch", region_name=EAST)
        sessions[0].get_credentials.assert_not_called()

    def test_denied_member_does_not_stop_later_accounts_and_is_retried(self, blocked):
        self.accounts = {SOURCE: "alpha", OTHER: "beta", THIRD: "gamma"}
        def member(root, current, account, *_):
            if account == OTHER:
                raise error("AccessDenied", "AssumeRole")
            return self.root
        rc, _ = self.run_scan(member)
        self.assertEqual(rc, 1)
        self.assertEqual(self.status["phase"], "incomplete")
        self.assertEqual(self.status["complete_accounts"], 2)
        self.assertIn("AssumeRole AccessDenied", self.status["accounts"][OTHER]["error"])
        self.assertNotIn("AUTHENTICATION", self.stderr)
        self.assertEqual([r["account"] for r in self.rows if r["region"] == "*"], [OTHER])
        self.args.resume = True
        self.reader.reset_mock()
        rc, _ = self.run_scan()
        self.assertEqual(rc, 0)
        self.assertEqual([c.args[1] for c in self.reader.call_args_list], [OTHER, OTHER])

    def test_partial_regional_attempt_retries_only_that_region(self, blocked):
        self.accounts = {SOURCE: "alpha"}
        def read(*args, **kwargs):
            record = evidence(*args, **kwargs)
            if args[3] == EAST:
                del record["alarms"]
                record["gaps"]["alarms"] = "DescribeAlarms AccessDenied"
            return record
        self.reader.side_effect = read
        rc, _ = self.run_scan()
        self.assertEqual(rc, 1)
        self.assertEqual(self.status["accounts"][SOURCE]["partial"], [EAST])
        self.assertEqual(self.status["accounts"][SOURCE]["complete"], [WEST])
        self.args.resume = True
        self.reader.reset_mock(side_effect=True)
        self.reader.side_effect = evidence
        rc, _ = self.run_scan()
        self.assertEqual(rc, 0)
        self.assertEqual([c.args[3] for c in self.reader.call_args_list], [EAST])
        attempts = json.loads((self.directory / (SOURCE + ".json")).read_text())["attempts"][EAST]
        self.assertEqual([r["gaps"] for r in attempts], [{"alarms": "DescribeAlarms AccessDenied"}, {}])

    def test_interrupt_retains_scope_and_prior_region(self, blocked):
        self.reader.side_effect = [evidence(self.root, SOURCE, "alpha", EAST, "aws", {}), KeyboardInterrupt()]
        rc, _ = self.run_scan()
        self.assertEqual(rc, 3)
        self.assertEqual(self.status["error"], "INTERRUPTED")
        self.assertEqual(self.status["accounts"][SOURCE]["complete"], [EAST])

    def test_wrong_source_role_will_not_resume(self, blocked):
        self.reader.side_effect = KeyboardInterrupt
        self.assertEqual(self.run_scan()[0], 3)
        self.args.resume = True
        self.root.client.return_value.get_caller_identity.return_value = dict(
            IDENTITY, Arn=IDENTITY["Arn"].replace("/reader/", "/other/"))
        self.reader.reset_mock()
        self.assertEqual(self.run_scan()[0], 3)
        self.assertIn("SOURCE_IDENTITY_CHANGED", self.status["error"])
        self.reader.assert_not_called()

    def test_initial_missing_credentials_can_resume_discovery(self, blocked):
        self.root.client.return_value.get_caller_identity.side_effect = NoCredentialsError()
        self.assertEqual(self.run_scan()[0], 3)
        self.assertIsNone(self.status["total_accounts"])
        self.reader.assert_not_called()
        self.args.resume = True
        self.root.client.return_value.get_caller_identity.side_effect = None
        self.assertEqual(self.run_scan()[0], 0)
        self.assertEqual(self.status["total_accounts"], 2)

    def test_changed_scope_rejected_before_aws(self, blocked):
        self.reader.side_effect = KeyboardInterrupt
        self.assertEqual(self.run_scan()[0], 3)
        self.args.resume = True
        self.args.region = [EAST]
        with patch.object(checkpoint.boto3, "Session") as session, redirect_stderr(StringIO()):
            self.assertEqual(checkpoint.run_checkpoint(self.args, {}, self.reader), 2)
        session.assert_not_called()

    def test_authentication_errors_escape_reader_and_sns_subreader(self, blocked):
        session = Mock()
        session.client.return_value.get_paginator.return_value.paginate.return_value = []
        with patch.object(aws_monitoring, "alarms", side_effect=error("ExpiredToken")), redirect_stderr(StringIO()):
            with self.assertRaises(ClientError):
                collect(session, SOURCE, "alpha", EAST, "aws", {}, ecs_rds_only=True, raise_auth=True)
        session.client.return_value.get_paginator.return_value.paginate.return_value = [
            {"Topics": [{"TopicArn": "synthetic"}]}]
        with patch.object(aws_monitoring, "subscriptions", side_effect=error("ExpiredToken")):
            with self.assertRaises(ClientError):
                list(aws_monitoring.topics(session, detailed=True, gaps={}))
        self.assertFalse(authentication_error(error("AccessDenied")))
        self.assertTrue(authentication_error(NoCredentialsError()))

    def test_unknown_regions_on_denial_then_enumerated_on_resume(self, blocked):
        self.args.region = None
        self.accounts = {SOURCE: "alpha", OTHER: "beta"}
        self.root.client.return_value.describe_regions.return_value = {
            "Regions": [{"RegionName": EAST}]}
        def member(root, current, account, *_):
            if account == OTHER:
                raise error("AccessDenied", "AssumeRole")
            return self.root
        self.assertEqual(self.run_scan(member)[0], 1)
        self.assertIsNone(self.status["accounts"][OTHER]["regions"])
        self.assertEqual(self.status["accounts"][SOURCE]["complete"], [EAST])
        self.args.resume = True
        self.reader.reset_mock()
        self.assertEqual(self.run_scan()[0], 0)
        self.assertEqual([(c.args[1], c.args[3]) for c in self.reader.call_args_list], [(OTHER, EAST)])

    def test_corrupt_evidence_cannot_certify_completion(self, blocked):
        self.assertEqual(self.run_scan()[0], 0)
        path = self.directory / (SOURCE + ".json")
        state = json.loads(path.read_text())
        del state["attempts"][EAST][-1]["alarms"]
        path.write_text(json.dumps(state))
        self.args.resume = True
        with patch.object(checkpoint.boto3, "Session") as session, redirect_stderr(StringIO()):
            self.assertEqual(checkpoint.run_checkpoint(self.args, {}, self.reader), 2)
        session.assert_not_called()

    def test_cli_checkpoint_dispatch(self, blocked):
        import collect_monitoring as cli
        self.accounts = {SOURCE: "alpha"}
        out, err = StringIO(), StringIO()
        with (patch.object(checkpoint.boto3, "Session", return_value=self.root),
              patch.object(checkpoint, "active_accounts", return_value=self.accounts),
              patch.object(cli, "collect", side_effect=evidence),
              patch.object(sys, "argv", ["collect", "--all", "--role", "readonly",
                                         "--region", EAST, "--ecs-rds-only",
                                         "--checkpoint-dir", str(self.directory)]),
              redirect_stdout(out), redirect_stderr(err)):
            self.assertEqual(cli.main(), 0)
        self.assertEqual(json.loads(out.getvalue())["region"], EAST)
        self.assertEqual(json.loads((self.directory / "status.json").read_text())["phase"], "complete")
