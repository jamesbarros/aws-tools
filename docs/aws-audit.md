# AWS monitoring audit

Read-only configuration audit for commercial AWS. No Grafana access or AWS changes. Use two commands so the report can be regenerated offline. Requires Python 3.10+, current Boto3, PyYAML and optionally kubectl. Work from the repository root in Bash. Store evidence and output outside Git.

## Pilot

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade boto3 PyYAML
python -m unittest discover -s tests
umask 077
export AWS_DEFAULT_REGION=us-east-1
python scripts/collect_monitoring.py --current --region us-east-1 --skip-kubernetes > pilot.jsonl
python scripts/check_monitoring.py --policy config/monitoring.yaml pilot.jsonl > pilot.tsv
```

Use an existing session with Organizations ListAccounts access, including for --current because account names affect scope. The pilot skips Kubernetes API calls. An EKS cluster without a context is an explicit gap even when its managed pool is visible.

## Organization run

Start in the management account or a delegated reader. Set ROLE_NAME to the actual role name or path trusted in member accounts. AdministratorAccess is a permission policy and does not identify that role. The current account uses the initial credentials. Each other active account gets an isolated STS session with verified account ID. No roles, profiles or kubeconfig files are created. The wrapper runs sequentially. Monitor expiration during long runs.

Prepare a private JSON object mapping each EKS cluster ARN to an existing trusted context, for example

```json
{"arn:aws:eks:us-east-1:111111111111:cluster/demo-prod":"demo-east"}
```

Kubernetes credentials come from the named context, independently of the Python session. The server must match the EKS endpoint. Private API servers require connectivity. Use --skip-kubernetes to explicitly omit workload reads if access is unavailable.

```bash
python scripts/collect_monitoring.py --all --role "${ROLE_NAME:?set ROLE_NAME}" \
  --all-regions --contexts "$HOME/monitoring-contexts.json" > aws.jsonl
python scripts/check_monitoring.py --policy config/monitoring.yaml aws.jsonl > aws.tsv
```

--all-regions enumerates enabled regions per account. Alternatively repeat --region for selected regions. Collection writes one JSON object per account/region including gaps. The report accepts multiple disjoint JSONL files. Check both exit statuses and stderr. Recorded collection gaps return 1 and permit a partial diagnostic report. A crash, cancellation, invalid input or truncated file invalidates the run. Compare the actual accounts and regions to the intended scope before trusting totals. An empty report can mean no production workloads matched.

## Reviewing the TSV

- Inspect COLLECTION_GAP and UNRESOLVED first. Look up the collector name, account, region or remaining hostname. An unscanned workload can hide an entire dependency.
- Filter notifications_complete to NO for alerts with missing, disabled or uncertain routes. Each alert is assessed separately including additional direct alerts. UNKNOWN channel values include filtered subscriptions or unrecognized actions. YES means recognizable confirmed configuration, never proven delivery.
- Filter result to NO_DIRECT_MATCH to investigate required checks without a matching direct metric. Compare against REVIEW_SCOPE rows for group, composite or expression alarms. UNVERIFIED means a required read failed. Neither proves an outage or missing Grafana coverage.
- PASS or PASS_EARLIER covers the numeric policy only. Check notifications separately. REVIEW_WINDOW includes different periods and evaluation counts. Review INSUFFICIENT_DATA and Aurora storage manually. Additional alerts receive routing checks only.
- Use resource_url, alarm_url and topic_urls after switching to the row's account (or topic owner). Links do not switch roles. Compare observed JSON, expected policy, scope reason, metric dimensions and subscription IDs. A shared alarm may appear for multiple resources. Deduplicate by alarm ARN when counting alerts.
- COMPARE_WITH_GRAFANA identifies a rule to check once access is available. It cannot establish a duplicate or justify deleting an alarm. Share a sanitized summary with the access request, not raw infrastructure evidence.

## Coverage and boundaries

The [policy](../config/monitoring.yaml) controls production matching, usage thresholds, sensitivity, averaging periods and required checks. This implementation supports its v1 checks and three channels only. Account or workload names match independently. ECS cluster/service/definition and EKS cluster/namespace/controller names are examined. The audit follows placement and includes shared pool members, ECS registered hosts and managed EKS node groups. Fargate needs no host check. One reason per target is retained. No assumptions about unrelated EC2 Name tags, scheduler eligibility or unmanaged idle capacity outside discovered pools.

Exact discovered hostnames are joined across all files to RDS instance and cluster endpoints. See [discovery limits](discovery.md) for recognized variables. No DNS alias expansion, proxy resolution, secrets, on-premises inventory or hidden connection configuration. Aurora storage needs separate cluster review. Conventional RDS free bytes use current allocated GiB. Direct CPU metrics use AWS/EC2 or AWS/RDS. Linux memory uses CWAgent mem_used_percent or mem_available_percent as operational alternatives. Validate the agent's accounting conventions locally.

CloudWatch metric and composite configuration only. No historical datapoint queries, delivery tests or automatic interpretation of arbitrary math, dashboard, log or composite rules. Only direct InstanceId or DBInstanceIdentifier dimensions establish host coverage. Group and complex candidates are regional leads and may be unrelated. Inspect all three routes on each alert. Known direct HTTPS hosts and email subscriptions are classified. Webhook URLs, email addresses, filter contents and credentials are omitted. Custom relays, managed chat integrations, filters and composite forwarding require review. Evidence includes internal identifiers and network names.

## Access and code map

- [collect_monitoring.py](../scripts/collect_monitoring.py) requires STS GetCallerIdentity, Organizations ListAccounts, STS AssumeRole for members and EC2 DescribeRegions for all-region mode. It uses the ECS/EKS readers documented in discovery.md, skipping ECS network and load balancer enrichment.
- [_aws_monitoring.py](../scripts/_aws_monitoring.py) adds ECS ListContainerInstances, EKS ListNodegroups and DescribeNodegroup, Auto Scaling DescribeAutoScalingGroups, RDS DescribeDBInstances and DescribeDBClusters, CloudWatch DescribeAlarms including composite access, SNS ListTopics, ListSubscriptionsByTopic and GetSubscriptionAttributes.
- [_monitoring_scope.py](../scripts/_monitoring_scope.py) resolves targets offline. [check_monitoring.py](../scripts/check_monitoring.py) joins alarm dimensions and SNS routes, checks policy and writes TSV. Neither analysis step authenticates to AWS.
