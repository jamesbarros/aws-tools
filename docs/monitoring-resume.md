# Resumable AWS monitoring collection

The collector can checkpoint a read-only scan across an AWS organization. It
continues past denied member accounts and partial service reads, and pauses if
the initiating credentials can no longer be verified. It uses direct AWS APIs,
not a Config inventory. The existing non-checkpoint CLI remains supported.

## Run and resume

Use Python 3.10+ and a current Boto3. Start with authorized, read-only credentials
and a role trusted in the member accounts. Set the SDK's initial region. For
example, to collect ECS/RDS evidence and all enabled regions:

```bash
umask 077
mkdir -p reports
export AWS_DEFAULT_REGION=us-east-1
python3 scripts/collect_monitoring.py --all --role YOUR_READ_ONLY_ROLE \
  --all-regions --ecs-rds-only --checkpoint-dir reports/ecs-rds-run-001 \
  > reports/ecs-rds-run-001.jsonl
```

For a smaller pilot use `--current` (omit `--role`) and `--region us-east-1`.
For named profiles, select the profile before executing; do not paste credentials
into the command or checkpoint. The source session still needs Organizations
ListAccounts, even for the current-account pilot. No IAM, alarm, or tag writes
are made.

If the source session expires, reauthenticate using the organization's normal
procedure (for an Identity Center profile, e.g. `aws sso login --profile PROFILE`
with that same profile selected when running Python). If credentials came
from temporary exported environment variables, replace them in the shell that
will launch the next invocation. Then run the same command with `--resume`:

```bash
python3 scripts/collect_monitoring.py --all --role YOUR_READ_ONLY_ROLE \
  --all-regions --ecs-rds-only --checkpoint-dir reports/ecs-rds-run-001 \
  --resume > reports/ecs-rds-run-001-resumed.jsonl
```

The resumed output is a **replacement full snapshot of the checkpoint**, not
an append-only delta. Use a new output filename to avoid truncating the earlier
report before the new invocation succeeds. Rerun the same command on any
authorization or transient failures after addressing their cause. The collector
does not retry denied role assumptions across each region. It continues to
later accounts.

## Credentials

- Boto3's original source credential chain is preserved when making regional
  clients. Providers such as ECS/EC2 roles and supported Identity Center or
  assume-role profiles may refresh their credentials automatically.
- The collector acquires and verifies a fresh member role session per region.
  If an AWS reader reports an authentication failure and source STS identity
  still verifies, it retries that region once with a fresh member role session.
  This bounds retries without an infinite loop.
- Exported STS credentials cannot renew themselves. Once the underlying source
  login or session is no longer valid, the collector checkpoints and exits.
  It does not initiate interactive login, store credentials, or circumvent MFA.
- A generic AccessDenied is an authorization error, not proof of expiration.
  Check role trust, IAM/SCP permissions, the denied API operation and the
  target account. Source STS identity verification does not prove service access.
- A single region that takes longer than repeated member sessions can make
  progress only if it finishes within one fresh session. Splitting such a
  region into smaller checkpoints is future work. SDK-level retries still
  handle ordinary retryable errors according to the configured SDK settings.

See [AWS SDK credential providers](https://docs.aws.amazon.com/sdkref/latest/guide/standardized-credentials.html)
and [AWS temporary credential lifetime](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_use-resources.html).

## Completion and evidence

The checkpoint directory must be new or empty on creation, private (0700), and
outside source control. It contains:

- `plan.json`: run ID, initial account roster, exact scope and collector code
  digest, and the verified source principal (a renewed role session may have
  a different session name).
- `status.json`: organization-wide progress and last update; total and complete
  account counts; each account's complete, partial, pending regions and gap
  reasons. Region scope is unknown until enumeration succeeds.
- `ACCOUNT_ID.json`: durable per-account evidence attempts and event history.
  Complete regions are not collected again. A partial regional result is
  retried as an entire region; preceding attempts remain available.
- `run.lock`: single-process checkpoint lock (macOS/Linux).

Results and metadata are written atomically. If interrupted before a regional
result is saved, that region remains pending or partial. After a crash, the
status file may still say running; resume reads the durable account files.
The plan is fixed after organization discovery; region lists are fixed when
successfully enumerated. Resume requires the same flags, source account/role
and collector code. Begin a new checkpoint for current inventory, new accounts
or regions, different policy of collection, or upgraded code. A resumed scan
combines observations from different times, not a point-in-time AWS snapshot.

Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | All planned accounts/regions completed without recorded gaps. Not a declaration that all monitoring is compliant. |
| 1 | Attempted scope remains incomplete; inspect status and retry. |
| 2 | Invalid checkpoint/configuration or another process holds the lock. |
| 3 | Paused (credentials, source verification, discovery failure, or operator interruption). Correct the issue and resume. |

Progress and renewal notices go to stderr. The collector's JSONL stdout
contains the most recent regional attempt plus explicit account-gap rows
for pending/blocked work. No credentials, webhook paths, or raw AWS exception
messages are stored by the checkpoint mechanism. The existing inventory data
may include sensitive operational names, identifiers, and notification
metadata; protect it as company data.

Inspect completion without contacting AWS:

```bash
python3 -m json.tool reports/ecs-rds-run-001/status.json
```

The existing ECS/RDS reports accept the JSONL snapshot unchanged. They run
offline, and they return nonzero if collection gaps remain:

```bash
python3 scripts/ecs_alarms.py reports/ecs-rds-run-001-resumed.jsonl > reports/ecs-alarms.tsv
python3 scripts/rds_alarms.py reports/ecs-rds-run-001-resumed.jsonl > reports/rds-alarms.tsv
python3 scripts/collection_review.py reports/ecs-rds-run-001-resumed.jsonl --gaps > reports/gaps.tsv
```

Checkpointing improves collection completeness visibility, not policy coverage.
It does not evaluate Grafana alerts, test notification delivery, or implement
new ECS/RDS monitoring checks. Do not equate inaccessible resources with absent
resources or a completed scan with a compliant environment.
