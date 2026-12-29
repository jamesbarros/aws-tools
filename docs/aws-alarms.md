# Production ECS and RDS alarm inventory

For an organization-wide run that can resume after authentication or permission failures, see [resumable monitoring collection](monitoring-resume.md).

Read configuration only. No Grafana, EKS, policy scoring, notifications or resource changes. Use Python 3.10+, current Boto3, an existing regional AWS session and an approved read-only role. Run from the repo root in Bash.

## Collect once

Keep snapshots private. They include names, database hosts, alarm actions and SNS subscription details including email addresses across scanned accounts, even outside production. Restrict the output directory. Never commit or paste raw reports into tickets.

```bash
umask 077
export AWS_DEFAULT_REGION=us-east-1
mkdir -p reports || exit 1
out=$(mktemp -d reports/run.XXXXXXXX) || exit 1
echo "$out"
python3 scripts/collect_monitoring.py --current --region us-east-1 --ecs-rds-only > "$out/pilot.jsonl"
```

The pilot requires Organizations ListAccounts even for a single account. The caller needs STS GetCallerIdentity and, for member accounts, AssumeRole. All-region scans use EC2 DescribeRegions. Regional reads use ECS ListClusters, ListServices, ListTasks, DescribeClusters, DescribeCapacityProviders, DescribeServices, DescribeTasks, DescribeTaskDefinition and DescribeContainerInstances, RDS DescribeDBClusters and DescribeDBInstances, CloudWatch DescribeAlarms including composites, SNS ListTopics, ListSubscriptionsByTopic and GetSubscriptionAttributes.

For the full inventory set AWS_READ_ROLE to the approved member role name. The caller account reuses its current session. Include shared accounts so a referenced database or central SNS topic can be resolved.

```bash
python3 scripts/collect_monitoring.py --all --role "${AWS_READ_ROLE:?Set AWS_READ_ROLE}" \
  --all-regions --ecs-rds-only > "$out/aws.jsonl" 2> "$out/collection.log"
```

Check the exit status and diagnostics before using results. Exit 1 from a completed scan indicates gaps. Preserve diagnostics, resolve and rerun before claiming completeness. Discard interrupted or failed captures. Use a fresh output directory for each run.

## Report offline

Use pilot.jsonl instead for a limited check. Neither report requires AWS credentials.

```bash
python3 scripts/ecs_alarms.py "$out/aws.jsonl" > "$out/ecs.tsv"
python3 scripts/rds_alarms.py "$out/aws.jsonl" > "$out/rds.tsv"
```

Both reports return 1 for recorded collection gaps and 2 for invalid input. Check stderr for unresolved dependencies and indirect alarms. An unreadable resource inventory can omit an entire region. Check collection.log even when reports exit 0.

- Test each name independently, ignoring case. A name qualifies if it contains `-prod` and excludes `non-prod`. A qualifying account includes all its resources. A qualifying ECS cluster includes all its services. A service can qualify independently. RDS instance or DB cluster names also qualify. Include RDS dependencies from production ECS, even in shared accounts, using the existing conservative desired and running workload scope.
- Count distinct resource ARNs. Rows repeat per matching metric input, alarm, transition and subscription. Cluster, service, task host, target group, DB instance and DB cluster associations are separate. Shared hosts and groups are candidate relationships. An input or composite association does not prove that this resource alone triggers the alarm.
- Check enabled separately from state. ALARM, OK and INSUFFICIENT_DATA are different transitions. no_alarm_action, non_sns, topic_unknown and no_subscriptions describe distinct configurations. A filtered subscription may reject the message. An unconfirmed subscription is pending. Configured does not prove delivery.
- Follow the topic and subscription ARNs to investigate. Emails and AWS targets are shown directly. Webhooks show hostname only. SMS is redacted. No forwarding beyond the SNS subscriber is inferred.
- no_dimension_match means no recognized dimension association in the snapshot. alarms_unknown means the local alarm read failed. Names alone never establish coverage. Review custom dimensions, query-only alarms, log filters, load-balancer-only metrics, idle hosts, unrecognized composite expressions and unscanned accounts separately. Composite links follow explicit alarm names or ARNs without evaluating logic or suppression. Inspect the snapshot for unassigned alarms. No delivery tests are performed.

## Review a completed run

Set `out=reports` for the original files or keep the new run directory from collection. Never combine retries into a single snapshot. Compare their gap reports separately.

```bash
python3 scripts/collection_review.py "$out/aws.jsonl" --gaps > "$out/gaps.tsv"
python3 scripts/collection_review.py "$out/aws.jsonl" --indirect > "$out/indirect.tsv"
python3 scripts/alarm_summary.py "$out/ecs.tsv"
python3 scripts/alarm_summary.py "$out/rds.tsv"
```

Use the actual report names if different. These commands need only Python 3.10+ and no credentials. The first two scan all accounts before production filtering. Exit 1 preserves useful output with recorded gaps. Exit 2 means discard output. Check collection.log for interruptions even if no gaps appear.

A star in the region column indicates an account-level failure. New account-level AWS API errors include operation and code. Older files cannot identify the operation. Indirect alarms are complex alarms with no explicit metric inputs. Some may already appear through their child alarms.

The summary counts distinct ARNs in one report and counts statuses by row, including repeated subscriptions and transitions. It cannot see missing accounts or prove delivery. Keep account IDs as text to retain leading zeros.
