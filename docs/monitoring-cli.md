# One-command ECS/RDS monitoring audit

The command-line audit is the first deployment interface. It uses existing collectors
and offline report generators; no database, Docker, or AWS changes are required.

## Run

Install Python 3.10+, boto3 and PyYAML. Use an existing AWS session with
Organizations ListAccounts, STS AssumeRole, and permissions to call the regional
ECS, RDS, CloudWatch, and SNS read APIs. Use a **dedicated read-only role** trusted
by each member account. The selected role is passed explicitly; the command does
not create roles or grant permissions. The initiating account uses its existing
session and must also be read-only.

From the repository root:

```bash
python3 -m pip install boto3 PyYAML
export AWS_DEFAULT_REGION=us-east-1
python3 scripts/monitoring_audit.py \
  --all --role YOUR_READ_ONLY_ROLE \
  --region us-east-1 \
  --output-dir reports/ecs-rds-audit-001
```

Repeat `--region` to include other regions, or replace it with `--all-regions`
to enumerate enabled regions in each account. `--all` is deliberately mandatory;
there is no implicit organization-wide execution. Output directories must be
empty or nonexistent and must be kept private.

## Outputs

- `evidence.jsonl`: authoritative machine-readable evidence, one JSON object
  per account/region. JSON Lines permits partial scans and streaming; each line
  is valid JSON. The source records include observed timestamps and explicit
  collection gaps.
- `monitoring.tsv`: offline policy assessment, including required checks,
  missing direct alarm matches, notification coverage and collection gaps.
- `ecs-alarms.tsv` and `rds-alarms.tsv`: resource-to-alarm matches and
  first-hop SNS subscription destinations.
- `manifest.json`: run timestamps, outputs, exit codes and completion status.

JSONL is the source of truth. Regenerate reports without AWS access:

```bash
python3 scripts/check_monitoring.py --policy config/monitoring.yaml \
  reports/ecs-rds-audit-001/evidence.jsonl > monitoring.tsv
python3 scripts/ecs_alarms.py reports/ecs-rds-audit-001/evidence.jsonl > ecs.tsv
python3 scripts/rds_alarms.py reports/ecs-rds-audit-001/evidence.jsonl > rds.tsv
```

Use `grep`, `awk`, or a spreadsheet to search TSV output. For structured JSONL
searches, `jq -c 'select(.account == "ACCOUNT_ID")'` can filter the source file.

## Limits and interpretation

The first iteration deliberately reuses existing collection and assessment code.
It inventories ECS and RDS, CloudWatch alarm configurations, and SNS subscriptions;
it does **not** prove notification delivery or fully interpret arbitrary composite,
metric-math, cross-account, or external Grafana alerts. A missing direct match
is not proof that no monitoring exists.

The current general monitoring policy evaluates RDS and ECS-associated EC2
host checks; it does **not yet** implement comprehensive native ECS service CPU
and memory coverage or a full pass/fail status for every ECS service. The alarm
inventory TSV helps identify those candidates for review. Tag compliance and
general-purpose JSON query/report tooling are future increments.

A nonzero run exit code means incomplete collection or report errors. An
`AccessDenied` is a gap, never proof that a resource or alarm is absent. Preserve
stderr, inspect the manifest, and do not treat partial reports as complete.
The collector can return partial JSONL while reporting failures. A terminated
or truncated run must be discarded and rerun into a new output directory.

Raw evidence can contain infrastructure names, identifiers, and notification
metadata. Keep it outside source control and company-sensitive data out of
public examples. No employer credentials or live data are required for tests.

See [AWS monitoring audit](aws-audit.md) for details and [monitoring policy](../config/monitoring.yaml)
for the current assessment rules.
