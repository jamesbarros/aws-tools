"""Run a trusted command sequentially with each selected account's AWS credentials.
python scripts/aws_org_run.py --all -- aws sts get-caller-identity
Requires an existing regional session, Organizations ListAccounts and STS.
The caller account reuses its current temporary credentials. Other accounts use
the named role. Child stdout passes through. Progress goes to stderr and runs/.
The command controls side effects. Stop on failure unless --continue-on-error.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime, timezone
from uuid import uuid4

import boto3
from botocore.exceptions import BotoCoreError, ClientError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.accounts import active_accounts, member


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all", action="store_true")
    scope.add_argument("--account", action="append", metavar="ID")
    scope.add_argument("--name", type=re.compile, metavar="REGEX")
    parser.add_argument("--exclude", action="append", default=[], metavar="ID")
    parser.add_argument("--role", default="AWSControlTowerExecution",
                        help="member role name or path (default: %(default)s)")
    parser.add_argument("--continue-on-error", action="store_true")
    split = argv.index("--") if "--" in argv else len(argv)
    try:
        args = parser.parse_args(argv[:split])
    except re.error as error:
        parser.error(str(error))
    args.command = argv[split + 1:]
    if not args.command or not args.command[0]:
        parser.error("expected -- COMMAND [ARG ...]")
    if sum(x == "--role" or x.startswith("--role=") for x in argv[:split]) > 1:
        parser.error("specify --role once")
    if not args.role.strip() or (args.name and not args.name.pattern.strip()):
        parser.error("empty role or name pattern")
    return args


def targets(accounts, args):
    """Reject typos before starting any command, including unknown exclusions."""
    unknown = (set(args.account or []) | set(args.exclude)) - accounts.keys()
    if unknown:
        raise ValueError("Unknown or inactive account: " + ", ".join(sorted(unknown)))
    selected = []
    for account, name in accounts.items():
        if args.account and account not in args.account:
            continue
        if args.name and not args.name.search(name):
            continue
        if account not in args.exclude:
            selected.append(account)
    if not selected:
        raise ValueError("No matching active accounts")
    return selected


def child_env(session, account):
    """Pass a fresh credential snapshot without modifying the parent environment."""
    creds = session.get_credentials().get_frozen_credentials()
    if not creds.token:
        raise RuntimeError("Temporary credentials required")
    env = os.environ.copy()
    for key in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SECURITY_TOKEN",
                "AWS_CREDENTIAL_EXPIRATION", "AWS_ACCOUNT_ID",
                "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_ROLE_ARN", "AWS_ROLE_SESSION_NAME"):
        env.pop(key, None)
    env.update(AWS_ACCESS_KEY_ID=creds.access_key, AWS_SECRET_ACCESS_KEY=creds.secret_key,
               AWS_SESSION_TOKEN=creds.token, AWS_REGION=session.region_name,
               AWS_DEFAULT_REGION=session.region_name, AWS_ORG_ACCOUNT_ID=account)
    return env


def run(args, log):
    def record(**event):
        event["time"] = datetime.now(timezone.utc).isoformat()
        print(json.dumps(event), file=log, flush=True)

    root = boto3.Session()
    if not root.region_name:
        raise ValueError("Configure a region or set AWS_DEFAULT_REGION")
    identity = root.client("sts").get_caller_identity()
    current = identity["Account"]
    partition = identity["Arn"].split(":")[1]
    accounts = active_accounts(root)
    selected = targets(accounts, args)
    caller_env = child_env(root, current) if current in selected else None
    record(event="plan", caller=identity["Arn"], region=root.region_name, targets=selected,
           role=args.role, executable=Path(args.command[0]).name, keep_going=args.continue_on_error)
    for account in selected:
        label = "caller session" if account == current else args.role
        print(f"{account} {accounts[account]} ({label})", file=sys.stderr)

    failed = False
    for account in selected:
        record(event="start", account=account)
        print(f"{account} starting", file=sys.stderr)
        try:
            if account == current:
                env = caller_env
            else:
                session = member(root, current, account, partition, args.role, "aws-org-run")
                env = child_env(session, account)
            result = subprocess.run(args.command, env=env)
            status = result.returncode
        except ClientError as error:
            status = error.response["Error"]["Code"]
        except (BotoCoreError, OSError, RuntimeError) as error:
            status = type(error).__name__
        record(event="finish", account=account, status=status)
        print(f"{account} status={status}", file=sys.stderr)
        if status != 0:
            failed = True
            if not args.continue_on_error:
                break
    return int(failed)


def main(argv):
    args = parse_args(argv)
    try:
        path = Path("runs") / f"{uuid4().hex}.jsonl"
        path.parent.mkdir(mode=0o700, exist_ok=True)
        print(f"Run log: {path}", file=sys.stderr)
        with path.open("x") as log:
            return run(args, log)
    except ClientError as error:
        sys.exit(error.response["Error"]["Code"])
    except (BotoCoreError, OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
