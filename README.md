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

Install Boto3 and run from an authenticated session with access to both Organizations ListAccounts and Config SelectAggregateResourceConfig, plus an STS identity check.

```bash
python3 scripts/production_counts.py --aggregator YOUR_AGGREGATOR --region us-east-1 > counts.tsv
```

Use the region where the aggregator lives, or omit --region for the configured service region. The query covers all source accounts and regions visible in that aggregator. It requires no member-account logins.

Each Config row counts once when either condition holds, using case-insensitive substring matching.

- The Organizations account name includes `-prod` and excludes `non-prod`.
- The Config resourceName or the value of the exact `Name` tag includes `-prod`, in any account. This includes a resource named `api-non-prod`. Other tags, ARNs and DNS names are not searched.

The TSV includes zeroes for the requested types with no matches. It measures Config inventory rows, not unique monitoring licenses. Unrecorded resources are invisible. Outside matching accounts, resources without either name are excluded. A failed read or unknown account stops the report before any counts are printed. Check exit status before using the file.
