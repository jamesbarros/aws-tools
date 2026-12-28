# ECS dependencies and log visibility

Use the [discovery prerequisites](discovery.md). Run from the repository root with Python 3.10+, current Boto3 and an authorized read-only role. Keep TSVs private and outside Git. These commands read metadata only. Never pass a Grafana token to the organization runner.

## One region across accounts

```bash
(
  set -eu
  umask 077
  export AWS_DEFAULT_REGION=us-east-1
  role=YOUR_READ_ONLY_MEMBER_ROLE
  for tool in ecs rds log; do
    python scripts/aws_org_run.py --all --role "$role" -- \
      python "scripts/${tool}_resources.py" --region "$AWS_DEFAULT_REGION" \
      > "${tool}-$AWS_DEFAULT_REGION.tsv"
  done
)
```

Check the exit status before continuing. The caller account uses its existing credentials. Start with one account if preferred. Repeat for each relevant region, including other database and logging regions. Supply only complete outputs from the same collection window. The join accepts repeated headers.

```bash
python scripts/combine_resources.py ecs-*.tsv rds-*.tsv > dependencies.tsv
```

Read each row as source account/region → cluster → service (if applicable) → task or desired configuration → definition revision → container → database evidence. Task rows include EC2 placement or Fargate when known. An empty compute field on a desired row is expected. Preserve ARNs as text. Use the RDS ARN for the destination account and region. Count distinct resource ARNs when reporting monitoring totals.

- ECS reads explicit environment values, including per-container task overrides. Known host/name conventions still work. Other keys can hold a bare AWS RDS hostname, host:port or single-host URL, including JDBC. Simple Postgres and MySQL-family paths can supply a logical database name. Raw URLs, userinfo and query strings stay out of the report. Variable names, resource IDs and database names are sensitive.
- Exact normalized host matches give endpoint evidence. A cluster endpoint expands to candidate members for monitoring. It cannot identify which server handled traffic. Unresolved, ambiguous and absent references stay distinct. Unmatched RDS resources are retained. No DNS expansion, proxy traversal, traffic measurement, ownership inference or secret retrieval.
- Use fresh ECS files. The combined report uses task-specific overrides. The older monitoring audit retains both desired and task evidence for conservative scope. Keep EKS separate.

## What the logs show

ECS records the log driver, group ARN (including destination region), container and configured stream prefix. For standard prefixed awslogs streams compare prefix/container/task-id with the actual stream name. RDS exports produce expected group names by instance or cluster. Verify against inventory, especially for engine-specific naming. An expected name is not evidence of ingestion.

The log scan needs logs:DescribeLogGroups. To inspect selected streams in one account, also allow logs:DescribeLogStreams and run, for example,

```bash
python scripts/log_resources.py --region us-east-1 --streams /hosts --streams /ecs/orders > streams.tsv
```

Use exact group names. Only selected groups incur stream enumeration. The output contains retention, stream names and last event times when available. Compare UTC timestamps to the expected workload cadence. Recent events can take time to appear. An instance ID in a stream name gives a possible host association. Join its EC2 ARN to compute. No match means unknown. Hostname-only streams need independent mapping. No log messages are read.

## Compare with Grafana

Use the [hidden token prompt](monitoring.md) in a separate shell with read access to data sources, dashboard folders and Grafana-managed alert rules in the intended organization. Run inside that prompt's subshell after exporting the token.

```bash
python scripts/grafana_log_refs.py ecs-*.tsv rds-*.tsv log-*.tsv > grafana-log-refs.tsv
```

Match the full log group ARN to the dependency report or host inventory. Each row distinguishes AWS group observation from Grafana configuration. Inspect the organization, CloudWatch data source UID, dashboard UID and panel ID or rule UID. Paused rules are labeled separately. The API reader fails on denied requests. Discard output on nonzero status.

Only literal CloudWatch logGroups[].arn references count. Name-only queries, variables, library panels, external alerting, inaccessible folders and other indirect queries can produce no_exact_reference. Review those manually. A reference does not prove a successful query, a working alert or notification delivery. This check does not evaluate CPU, memory or 5xx metric coverage.
