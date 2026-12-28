"""Offline tests for the account boundary, child environment and exit status."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import aws_org_run as runner

HOME, OTHER = "111111111111", "222222222222"
COMMAND = ["--role", "team/reader", "--", "tool", "--name", "a b", "$HOME"]


def session(account):
    obj = Mock(region_name="us-east-1")
    obj.client.return_value.get_caller_identity.return_value = {
        "Account": account, "Arn": f"arn:aws:iam::{account}:user/demo"}
    obj.get_credentials.return_value.get_frozen_credentials.return_value = Mock(
        access_key="key" + account, secret_key="private", token="token" + account)
    return obj


class OrgRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.root = session(HOME)
        self.api = self.root.client.return_value
        self.api.get_paginator.return_value.paginate.return_value = [
            {"Accounts": [{"Id": HOME, "Name": "home", "State": "ACTIVE"}]},
            {"Accounts": []},
            {"Accounts": [{"Id": OTHER, "Name": "app-prod", "State": "ACTIVE"},
                          {"Id": "333333333333", "Name": "old", "State": "SUSPENDED"}]}]
        self.api.assume_role.return_value = {"Credentials": {
            "AccessKeyId": "key" + OTHER, "SecretAccessKey": "private", "SessionToken": "token" + OTHER}}
        self.child = session(OTHER)
        self.launch = Mock(return_value=Mock(returncode=0))
        for manager in [patch.object(runner.boto3, "Session", side_effect=[self.root, self.child]),
                        patch.object(runner.subprocess, "run", self.launch),
                        patch("socket.socket.connect", side_effect=AssertionError("Network")),
                        patch.object(sys, "stderr", io.StringIO()),
                        patch.dict(os.environ, {"AWS_PROFILE": "demo", "AWS_SECURITY_TOKEN": "old"}, clear=True)]:
            manager.start()
            self.addCleanup(manager.stop)

    def test_all_active_separate_environments_and_audit(self):
        self.assertEqual(runner.main(["--all"] + COMMAND), 0)
        self.assertEqual(self.launch.call_count, 2)
        for call, account in zip(self.launch.call_args_list, (HOME, OTHER)):
            self.assertEqual(call.args, (COMMAND[3:],))
            env = call.kwargs["env"]
            self.assertEqual(env["AWS_SESSION_TOKEN"], "token" + account)
            self.assertEqual(env["AWS_ACCESS_KEY_ID"], "key" + account)
            self.assertEqual(env["AWS_SECRET_ACCESS_KEY"], "private")
            self.assertNotIn("AWS_PROFILE", env)
            self.assertNotIn("AWS_SECURITY_TOKEN", env)
        self.assertEqual(os.environ["AWS_PROFILE"], "demo")
        self.api.assume_role.assert_called_once_with(
            RoleArn=f"arn:aws:iam::{OTHER}:role/team/reader", RoleSessionName="aws-org-run")
        log = next(Path("runs").glob("*.jsonl")).read_text()
        for value in ("private", "token", "$HOME"):
            self.assertNotIn(value, log)
        self.assertEqual([json.loads(line)["event"] for line in log.splitlines()],
                         ["plan", "start", "finish", "start", "finish"])

    def test_invalid_selection(self):
        for scope in ([], ["--name", "["], ["--all", "--account", HOME]):
            with self.assertRaises(SystemExit):
                runner.parse_args(scope + COMMAND)
        for scope in (["--account", OTHER], ["--name", "missing"], ["--all", "--exclude", HOME]):
            with self.assertRaises(ValueError):
                runner.targets({HOME: "home"}, runner.parse_args(scope + COMMAND))
        self.launch.assert_not_called()

    def test_mismatched_identity(self):
        self.child.client.return_value.get_caller_identity.return_value = {"Account": HOME}
        self.assertEqual(runner.main(["--name=-prod$"] + COMMAND), 1)
        self.launch.assert_not_called()

    def test_denied_role_never_uses_parent(self):
        self.api.assume_role.side_effect = ClientError({"Error": {"Code": "AccessDenied"}}, "AssumeRole")
        self.assertEqual(runner.main(["--all", "--exclude", HOME] + COMMAND), 1)
        self.launch.assert_not_called()
        self.assertIn("AccessDenied", sys.stderr.getvalue())

    def test_stop_on_failure(self):
        self.launch.return_value.returncode = 9
        self.assertEqual(runner.main(["--all"] + COMMAND), 1)
        self.launch.assert_called_once()

    def test_continue_still_fails(self):
        self.launch.side_effect = [Mock(returncode=9), Mock(returncode=0)]
        self.assertEqual(runner.main(["--all", "--continue-on-error"] + COMMAND), 1)
        self.assertEqual(self.launch.call_count, 2)

    def test_no_long_lived_caller_keys(self):
        self.root.get_credentials.return_value.get_frozen_credentials.return_value.token = None
        with self.assertRaisesRegex(SystemExit, "Temporary credentials"):
            runner.main(["--account", HOME] + COMMAND)
        self.launch.assert_not_called()

    def test_default_role(self):
        self.assertEqual(runner.main(["--account", OTHER, "--", "tool"]), 0)
        self.api.assume_role.assert_called_once_with(
            RoleArn=f"arn:aws:iam::{OTHER}:role/AWSControlTowerExecution",
            RoleSessionName="aws-org-run")
        self.launch.assert_called_once()

    def test_no_command_or_duplicate_role(self):
        for argv in (["--all"], ["--all", "--"], ["--all", "--role=test"] + COMMAND):
            with self.assertRaises(SystemExit):
                runner.parse_args(argv)


class AccountFields(unittest.TestCase):
    def test_legacy_status_and_state_precedence(self):
        root = session(HOME)
        root.client.return_value.get_paginator.return_value.paginate.return_value = [
            {"Accounts": [dict(Id=HOME, Name="home", Status="ACTIVE")]},
            {"Accounts": [dict(Id=OTHER, Name="old", Status="ACTIVE", State="CLOSED"),
                          dict(Id="333333333333", Name="paused", Status="SUSPENDED")]}]
        self.assertEqual(runner.active_accounts(root), {HOME: "home"})

    def test_missing_state_stops_discovery(self):
        root = session(HOME)
        root.client.return_value.get_paginator.return_value.paginate.return_value = [
            {"Accounts": [dict(Id=HOME, Name="home", State="ACTIVE")]},
            {"Accounts": [dict(Id=OTHER, Name="unknown")]}]
        with self.assertRaisesRegex(RuntimeError, OTHER):
            runner.active_accounts(root)
