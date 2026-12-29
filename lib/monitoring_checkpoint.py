"""Private, local account/region checkpoints for the sequential read-only audit."""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from lib.accounts import active_accounts, member
from lib.monitoring_auth import RegionalSession, authentication_error, reason

AWS_ERRORS = (ClientError, BotoCoreError, RuntimeError)
ALL_READERS = ("databases", "capacity", "pools", "ecs", "eks", "alarms", "topics")
ECS_RDS_READERS = ("databases", "ecs", "alarms", "topics")


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    """A crash leaves the previous complete file, not a truncated checkpoint."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".checkpoint-", delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(value, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temp.unlink()
            raise
    try:
        os.replace(temp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temp.unlink(missing_ok=True)


def read_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def principal(identity):
    """Allow a different session name, not a different account or role."""
    arn = identity["Arn"]
    if ":assumed-role/" in arn:
        arn = arn.rsplit("/", 1)[0]
    return {"account": identity["Account"], "partition": arn.split(":")[1], "principal": arn}


def configuration(args, contexts):
    return dict(all=args.all, role=args.role, regions=sorted(set(args.region)) if args.region else None,
                ecs_rds_only=args.ecs_rds_only, skip_kubernetes=args.skip_kubernetes,
                contexts=contexts)


def implementation_digest():
    root = Path(__file__).resolve().parents[1]
    files = [root / "scripts/collect_monitoring.py", *sorted((root / "lib").glob("*.py"))]
    digest = hashlib.sha256()
    for file in files:
        digest.update(str(file.relative_to(root)).encode() + b"\0" + file.read_bytes())
    return digest.hexdigest()


class CheckpointMismatch(ValueError):
    pass


class Checkpoint:
    """Plan is fixed after account discovery; previous regional attempts remain in each account file."""
    def __init__(self, directory, config, resume):
        self.directory = directory
        self.plan_path = directory / "plan.json"
        if resume:
            self.plan = read_json(self.plan_path)
            if self.plan["schema_version"] != 1 or self.plan["configuration"] != config:
                raise CheckpointMismatch("Checkpoint version or configuration mismatch; use original options")
            if self.plan["implementation_sha256"] != implementation_digest():
                raise CheckpointMismatch("Collector implementation changed; begin a new run")
        else:
            if self.plan_path.exists():
                raise CheckpointMismatch("Checkpoint already exists; specify --resume or a new directory")
            self.plan = dict(schema_version=1, run_id=str(uuid4()), created=now(),
                             configuration=config, implementation_sha256=implementation_digest(),
                             source=None, accounts=None)
            atomic_json(self.plan_path, self.plan)
        self.states = {}
        for account in self.plan["accounts"] or {}:
            path = self.path(account)
            self.states[account] = read_json(path) if path.exists() else self.new_account()
            state = self.states[account]
            if not isinstance(state["attempts"], dict) or not isinstance(state["events"], list):
                raise ValueError("Invalid account checkpoint")
            for region, attempts in state["attempts"].items():
                if region not in (state["regions"] or []) or not attempts:
                    raise ValueError("Unexpected regional checkpoint")
                for record in attempts:
                    self.validate_record(account, region, record)

    def path(self, account):
        if not (len(account) == 12 and account.isascii() and account.isdigit()):
            raise ValueError("Invalid checkpoint account ID")
        return self.directory / (account + ".json")

    def new_account(self):
        return dict(regions=self.plan["configuration"]["regions"], attempts={}, error=None, events=[])

    def discover(self, source, accounts):
        self.plan.update(source=source, accounts=accounts)
        atomic_json(self.plan_path, self.plan)
        self.states = {account: self.new_account() for account in accounts}

    def save(self, account):
        atomic_json(self.path(account), self.states[account])
        self.status("running")

    def status(self, phase, error=None):
        accounts = {}
        for account, state in self.states.items():
            regions = state["regions"]
            completed = [r for r in regions or [] if self.complete(account, r)]
            partial = [r for r in regions or [] if r in state["attempts"] and r not in completed]
            pending = [r for r in regions or [] if r not in state["attempts"]]
            accounts[account] = dict(name=self.plan["accounts"][account], regions=regions,
                                     complete=completed, partial=partial, pending=pending,
                                     region_gaps={r: state["attempts"][r][-1]["gaps"] for r in partial},
                                     error=state["error"],
                                     status="complete" if regions and len(completed) == len(regions)
                                     and not state["error"] else "incomplete")
        summary = dict(run_id=self.plan["run_id"], updated=now(), phase=phase, error=error,
                       total_accounts=len(accounts) if self.plan["accounts"] is not None else None,
                       complete_accounts=sum(a["status"] == "complete" for a in accounts.values()),
                       accounts=accounts)
        atomic_json(self.directory / "status.json", summary)
        return summary

    def validate_record(self, account, region, record):
        mode = self.plan["configuration"]["ecs_rds_only"]
        readers = ECS_RDS_READERS if mode else ALL_READERS
        if (record["account"] != account or record["name"] != self.plan["accounts"][account]
                or record["region"] != region or record["partition"] != self.plan["source"]["partition"]
                or not isinstance(record["gaps"], dict)
                or (mode and record.get("inventory") != "ecs-rds-v1")
                or any(key not in record and key not in record["gaps"] for key in readers)):
            raise ValueError("Invalid regional checkpoint evidence")

    def complete(self, account, region):
        attempts = self.states[account]["attempts"].get(region, [])
        return bool(attempts and not attempts[-1]["gaps"])

    def emit(self):
        """One report-compatible row per attempted region, plus explicit account gaps."""
        for account, state in self.states.items():
            for region in sorted(state["attempts"]):
                print(json.dumps(state["attempts"][region][-1]))
            pending = [r for r in state["regions"] or [] if r not in state["attempts"]]
            if state["error"] or state["regions"] is None or pending:
                detail = state["error"] or ("Pending regions: " + ", ".join(pending)
                                            if pending else "Regions not discovered")
                if pending and state["error"]:
                    detail += "; pending regions: " + ", ".join(pending)
                print(json.dumps(dict(account=account, name=self.plan["accounts"][account],
                                      region="*", partition=self.plan["source"]["partition"],
                                      observed=now(), gaps={"account": detail})))
        sys.stdout.flush()


class Pause(Exception):
    """Source credentials or the ability to verify them are unavailable."""


def verify_source(root, expected=None):
    try:
        identity = principal(root.client("sts").get_caller_identity())
    except AWS_ERRORS as error:
        label = "AUTHENTICATION" if authentication_error(error) else "SOURCE_UNVERIFIED"
        raise Pause(label + ": " + reason(error)) from None
    if expected is not None and identity != expected:
        raise Pause("SOURCE_IDENTITY_CHANGED: use the original source account and role")
    return identity


def failed_region(account, name, region, partition, error, ecs_rds_only):
    readers = ECS_RDS_READERS if ecs_rds_only else ALL_READERS
    record = dict(account=account, name=name, region=region, partition=partition,
                  observed=now(), gaps={key: reason(error) for key in readers})
    if ecs_rds_only:
        record["inventory"] = "ecs-rds-v1"
    return record


def account_error(checkpoint, account, error):
    state = checkpoint.states[account]
    state["error"] = reason(error)
    state["events"].append(dict(time=now(), stage="account", error=state["error"]))
    checkpoint.save(account)
    print(account, state["error"], file=sys.stderr)


def scan(root, checkpoint, args, contexts, collect):
    source = verify_source(root, checkpoint.plan["source"])
    current, partition = source["account"], source["partition"]
    if checkpoint.plan["accounts"] is None:
        if checkpoint.plan["source"] is None:
            checkpoint.plan["source"] = source
            atomic_json(checkpoint.plan_path, checkpoint.plan)
        try:
            accounts = {a: n for a, n in active_accounts(root).items() if args.all or a == current}
        except AWS_ERRORS as error:
            label = "AUTHENTICATION" if authentication_error(error) else "DISCOVERY_FAILED"
            raise Pause(label + ": " + reason(error)) from None
        if not accounts:
            raise Pause("DISCOVERY_FAILED: no matching active accounts")
        checkpoint.discover(source, accounts)
    print("Resolved accounts:", ", ".join(checkpoint.plan["accounts"]), file=sys.stderr)
    checkpoint.status("running")

    for account, name in checkpoint.plan["accounts"].items():
        state = checkpoint.states[account]
        if state["regions"] and all(checkpoint.complete(account, r) for r in state["regions"]):
            if state["error"]:
                state["error"] = None
                checkpoint.save(account)
            continue
        verify_source(root, source)
        if state["regions"] is None:
            try:
                session = member(root, current, account, partition, args.role)
                regions = sorted({r["RegionName"] for r in session.client("ec2").describe_regions()["Regions"]})
                if not regions:
                    raise RuntimeError("No enabled regions")
                state["regions"] = regions
                state["error"] = None
                checkpoint.save(account)
            except AWS_ERRORS as error:
                account_error(checkpoint, account, error)
                verify_source(root, source)
                continue
        for region in state["regions"]:
            if checkpoint.complete(account, region):
                continue
            verify_source(root, source)
            # Acquire a new member session for every region, and retry one credential
            # failure with a fresh session if the source still authenticates.
            for attempt in range(2):
                state["events"].append(dict(time=now(), stage="region_started", region=region))
                checkpoint.save(account)
                stage = "assume_role"
                try:
                    session = member(root, current, account, partition, args.role)
                    stage = "collect"
                    record = collect(RegionalSession(session, region), account, name, region, partition,
                                     contexts, ecs_rds_only=args.ecs_rds_only, raise_auth=True)
                except AWS_ERRORS as error:
                    failure = reason(error)
                    state["events"].append(dict(time=now(), stage="region_failed", region=region, error=failure))
                    checkpoint.save(account)
                    # If the initiating credential has died, stop now, leaving later
                    # regions pending. A denied member role is not an expired token.
                    verify_source(root, source)
                    if authentication_error(error) and attempt == 0:
                        print(account, region, failure, "- renewing member session once", file=sys.stderr)
                        continue
                    if stage == "assume_role":
                        account_error(checkpoint, account, error)
                        break
                    record = failed_region(account, name, region, partition, error, args.ecs_rds_only)
                checkpoint.validate_record(account, region, record)
                state["attempts"].setdefault(region, []).append(record)
                state["events"].append(dict(time=now(), stage="region_finished", region=region,
                                            gaps=record["gaps"]))
                state["error"] = None
                checkpoint.save(account)
                if record["gaps"]:
                    print(account, region, record["gaps"], file=sys.stderr)
                break
            if state["error"]:
                # No member role: do not repeat the same denied assumption for every region.
                break


def run_checkpoint(args, contexts, collect):
    directory = args.checkpoint_dir.expanduser().resolve()
    if not args.resume:
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        if any(directory.iterdir()):
            print("Checkpoint directory must be new or empty", file=sys.stderr)
            return 2
    if not directory.is_dir() or directory.stat().st_mode & 0o077:
        print("Checkpoint directory must be private (chmod 700)", file=sys.stderr)
        return 2
    old_umask = os.umask(0o077)
    try:
        with (directory / "run.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Checkpoint is already in use", file=sys.stderr)
                return 2
            try:
                checkpoint = Checkpoint(directory, configuration(args, contexts), args.resume)
            except CheckpointMismatch as error:
                print(str(error), file=sys.stderr)
                return 2
            except (OSError, ValueError, KeyError, TypeError) as error:
                print("Invalid checkpoint:", type(error).__name__, file=sys.stderr)
                return 2
            phase, error = "finished", None
            try:
                root = boto3.Session()
                if not root.region_name:
                    raise Pause("CONFIGURATION: configure the initial AWS region")
                scan(root, checkpoint, args, contexts, collect)
            except Pause as exc:
                phase, error = "paused", str(exc)
            except KeyboardInterrupt:
                phase, error = "paused", "INTERRUPTED"
            except AWS_ERRORS as exc:
                phase, error = "paused", reason(exc)
            result = checkpoint.status(phase, error)
            if phase == "finished":
                phase = "complete" if result["complete_accounts"] == result["total_accounts"] else "incomplete"
                result = checkpoint.status(phase)
            checkpoint.emit()
            print("Checkpoint:", directory, file=sys.stderr)
            print("Completed accounts:", result["complete_accounts"], "/", result["total_accounts"], file=sys.stderr)
            if error:
                print(error, "- correct the problem, then rerun with --resume", file=sys.stderr)
            if phase == "paused":
                return 3
            return int(result["complete_accounts"] != result["total_accounts"])
    except OSError as exc:
        print("Checkpoint storage failed:", type(exc).__name__, "- no further scans dispatched", file=sys.stderr)
        return 2
    finally:
        os.umask(old_umask)
