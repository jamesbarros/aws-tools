# AWS Tools

Start with the [standalone discovery guide](docs/discovery.md). Run one read-only Python command per account and region using existing credentials. EKS also requires kubectl. The first milestone exercises RDS, ECS and EKS against synthetic fixtures. The output columns are provisional.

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

## Monitoring audit

Start with [Grafana data source discovery](docs/monitoring.md) and the [monitoring policy](config/monitoring.yaml). The standalone collector inventories visible sources. Alert matching, notification checks and migration reporting are planned.

## AWS-only audit

See [AWS collection and offline reporting](docs/aws-audit.md) for the pilot, organization run, permissions, limitations and report filters. Grafana comparison is deferred.
