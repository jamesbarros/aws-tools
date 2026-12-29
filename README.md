# AWS Tools

See [AWS alarm inventory](docs/aws-alarms.md) for separate production ECS and RDS reports, including SNS destinations.

For long organization-wide scans, use [resumable monitoring collection](docs/monitoring-resume.md) to checkpoint progress, recover from credential expiration and retry only unfinished regions.

## Generated reports

Keep operational evidence out of Git. Use a private directory under `reports/` for each run, as shown in the [alarm inventory guide](docs/aws-alarms.md). Git ignores `reports/`, `*.log`, `*.jsonl` and `*.tsv`. Move existing generated JSON files into `reports/` after checking their contents. JSON configuration and synthetic fixtures elsewhere remain trackable. Ignore rules do not protect files already tracked by Git.

## Where to start

Run commands from [scripts/](scripts/) with `python3`. Each script locates the repository from its own file path. Keep [lib/](lib/) beside [scripts/](scripts/) when deploying to Jenkins. No package installation or PYTHONPATH change is needed for local imports. External dependencies still apply.

| Task | Command in scripts/ | Shared implementation in lib/ |
|---|---|---|
| Run a command across accounts | aws_org_run.py | accounts.py |
| Discover workload dependencies | ecs_resources.py, eks_resources.py, rds_resources.py, log_resources.py | discovery.py, ecs.py, eks.py, workload.py, rds_refs.py |
| Join discovery TSVs | combine_resources.py | evidence.py |
| Count Config resources | production_counts.py | scope.py |
| Collect AWS monitoring evidence | collect_monitoring.py | accounts.py, aws_monitoring.py, ecs.py, eks.py |
| Report on saved monitoring snapshots | ecs_alarms.py, rds_alarms.py, check_monitoring.py | snapshot.py, scope.py, alarm_inventory.py |
| Inspect scan gaps, indirect alarms and TSV counts | collection_review.py, alarm_summary.py | snapshot.py for JSONL |
| Inspect Grafana sources and log references | grafana_datasources.py, grafana_log_refs.py | grafana.py, evidence.py |

Keep shared functions in `lib/`. Import them from commands or other library modules. Never import one command from another or from the library. Tests live in `tests/`. Run `AWS_EC2_METADATA_DISABLED=true python3 -m unittest discover -s tests` from the repo root.

Start with the [standalone discovery guide](docs/discovery.md). Run one read-only Python command per account and region using existing credentials. EKS also requires kubectl. The first milestone exercises RDS, ECS and EKS against synthetic fixtures. The output columns are provisional.

## Run a command across accounts

From the repository root with Boto3 installed, use an existing AWS session with a configured region, Organizations ListAccounts and permission to assume the target roles. Start with one account.

```bash
python scripts/aws_org_run.py --account 111122223333 -- aws sts get-caller-identity
python scripts/aws_org_run.py --all -- aws sts get-caller-identity
python scripts/aws_org_run.py --name='-prod$' --exclude 111122223333 --role team/reader -- python scripts/rds_resources.py --region us-east-1
```

Select active accounts with exactly one of `--all`, repeated `--account ID`, or `--name REGEX` (case-sensitive search). Repeat `--exclude ID` to omit accounts. Unknown or inactive IDs abort the run. The list prints to stderr and execution starts immediately.

**Privilege boundary.** Member accounts use `AWSControlTowerExecution` by default. Treat this as administrator access. Override with `--role NAME_OR_PATH` for narrower permissions. If the calling account is selected, it uses the original temporary session even with an override. Exclude its ID to skip it. A failed role assumption never falls back to caller credentials.

The command after `--` runs directly, sequentially, once per target. It receives standard temporary AWS credentials, the session region and `AWS_ORG_ACCOUNT_ID`. Use trusted commands that honor environment credentials. The runner does not sandbox children, refresh their credentials, enforce read-only actions or change kubectl contexts. Child output passes through unchanged, including repeated headers.

The runner stops on first failure. Add `--continue-on-error` before `--` to finish the list. Either way, any failure means a nonzero exit. Each run writes a private-directory JSONL plan and account events under `runs/`, omitting child arguments and credentials. Protect child output separately. This standalone utility is independent of the proposed YAML job runner.

## Later stages

Review sample output before building tag listing and TSV combination. Combine complete regional inventories across accounts before interpreting shared capacity or filtering by application. Keep discovery immutable and write derived results to stdout. Never use dependency output as authorization to tag a resource.

The [engineering charter](AGENTS.md) and [future wrapper design](docs/configuration.md) describe the broader project. The scripts do not require a wrapper, YAML job or database. A future runner can pass child arguments after `--`.

### Example review

Two deployments, demo-orders and demo-catalog, reference different databases on demo-db. A reviewer confirms different business units for the deployments. The proposed host tag is `BusinessUnit=shared`. Store each logical database relationship externally. If a third deployment references only a secret, record an unresolved consumer. Never infer a 50/50 bill from two names.

Keep ownership, consumption and cost allocation separate. Later reporting can use AWS split cost data for EC2-backed tasks and pods, direct Fargate billing where identifiable, and database-specific load and storage measures. Count parent charges only once. Show idle, estimated and unallocated costs explicitly.

## 4. Permissions and change control

| Identity | Intended access |
| --- | --- |
| Organization reader | List accounts and assume designated discovery roles |
| Discovery role | Required service list and describe operations, tag reads and caller verification |
| Kubernetes reader | Scoped get and list on approved workload types and pods |
| Tag writer | Approved resource types and tag keys only, isolated from the runner |
| Billing reader | Read designated exports and query results when billing work begins |

Define exact actions per tool before deployment. Do not grant secret-value retrieval, parameter decryption, Kubernetes Secret reads or deployment permissions to discovery. Task definitions can contain plaintext credentials. Persist only allowlisted metadata. Exclude raw configurations, local databases, credentials, logs and reports from source control. Treat standalone script output as sensitive.

Reviewers can approve, correct, mark shared, defer or reject each proposal. Store reviewer identity, effective date, evidence and old and proposed values. Imported CSV decisions must match known row IDs and an authenticated review. Bind approval to an immutable plan digest in a trusted store. Editing the plan invalidates approval.

Apply only approved entries through a separate writer. Route Terraform, CloudFormation and GitOps resources to their source definitions. Skip unknown management methods. Recheck identity and prior values immediately before each write. Skip stale entries, preserve unrelated keys and verify by rereading. Record individual outcomes. Rollback requires a reviewed inverse plan and a current-value check. Never force a deployment to propagate tags.

## Production monitoring counts

Run from the account hosting the organization Config aggregator with an existing AWS session and Boto3.

```bash
python3 scripts/production_counts.py > counts.tsv
```

The command uses STS identity, Config DescribeConfigurationAggregators, Organizations ListAccounts and Config SelectAggregateResourceConfig. It targets `aws-controltower-ConfigAggregatorForOrganizations` in the configured service region. The region locates the aggregator. The query has no source-region filter. No member logins or root credentials are needed.

Specify --region if the aggregator lives elsewhere. Use --aggregator for a different named organization aggregator, for example after a landing zone change. The script checks OrganizationAggregationSource.AllAwsRegions and stops on missing or restricted coverage. It never falls back to another aggregator.

```bash
python3 scripts/production_counts.py --region us-east-1 --aggregator YOUR_AGGREGATOR > counts.tsv
```

Count each Config row once if any of these names contains `-prod` without `non-prod`, case-insensitively. Check each name independently.

- Organizations account name (includes every selected resource type in a matching account).
- Config resourceName or exact Name tag value (includes matching resources even in non-prod accounts).

For example, in a sandbox account, web-prod counts and web-non-prod does not. The TSV includes zeros for all requested types without matches. Counts reflect recorded Config rows, not unique licenses. An all-region setting cannot guarantee that every source records each type or is up to date. Check recorder and aggregator coverage before quoting. Failed reads, unknown accounts and ambiguous selections stop output. Check exit status before using the file.

## ECS dependencies and log visibility

[Join ECS tasks with RDS, EC2 and CloudWatch Logs](docs/ecs-logging.md) across successful regional TSVs. Optionally check visible Grafana dashboard and alert queries for exact log group references.

## Monitoring audit

Start with [Grafana data source discovery](docs/monitoring.md) and the [monitoring policy](config/monitoring.yaml). The standalone collector inventories visible sources. Metric alert matching, notification checks and migration reporting are planned.

## AWS-only audit

See [AWS collection and offline reporting](docs/aws-audit.md) for the pilot, organization run, permissions, limitations and report filters. Grafana comparison is deferred.
