# AWS Tools

Design proposal • No executable tools yet

AWS Tools will run trusted scripts across AWS Organizations accounts, trace application dependencies, and help reviewers verify business unit tags before changes reach AWS. The first release targets Python, Boto3 and the command line. Docker, web interfaces and persistent inventory databases are deferred.

## 1. Account runner

Read the [engineering charter](AGENTS.md) and [configuration contract](docs/configuration.md). The proposed CLI combines YAML and command-line values without precedence. Every applicable setting must be explicit. Conflicts and omissions stop the run before dispatch.

For example, [the synthetic job](examples/synthetic.yaml) leaves account selection to the operator. The proposed command `awsops plan examples/synthetic.yaml --match '^demo-'` previews matching accounts. A separate `run` invocation resolves and displays its own targets before dispatch.

For AWS execution, enumerate all Organizations pages using State. Follow continuation tokens even after empty pages. Reject incomplete enumeration. Assume the specified target role and verify the effective account with STS before each dispatch. Never fall back to the source identity. Keep each account's temporary credentials isolated.

## 2. Tool contract

| Component | Responsibility |
| --- | --- |
| Runner | Select targets, authenticate, enforce timeouts, collect outcomes and write reports |
| Native Python tool | Declare name, scope, access mode, input schema, required permissions and output columns |
| Context | Provide an isolated session, account ID and name, applicable region, run ID, settings and redacting logger |
| Result | Emit typed rows, warnings and coverage gaps. Distinguish empty success from failed discovery |
| Reporter | Add target identity, timestamps and status. Produce JSON and spreadsheet-safe CSV from the same rows |

Native tools implement `run(context)`. They use the supplied session and leave account traversal to the runner. A tool that discovers a dependency outside scope records an unresolved reference. It cannot silently expand the target set.

Standalone scripts run only through the CLI as trusted local subprocesses. Pass arguments directly without shell interpolation. Give each child an isolated environment with temporary discovery credentials and region. Capture exit status and separate output streams per target. Arbitrary stdout has no assumed CSV schema. Report expired credentials and allow targeted reruns. Never automatically replay a script after a timeout.

A subprocess can access local files or select other credentials. The runner provides no sandbox. Only reviewed scripts belong here.

## 3. Trace and verify

Share inventory readers. Independently compare approved expectations to fresh observations without rerunning the ownership classifier.

1. Start from an ECS service, task definition revision or EKS workload. Record running and desired revisions separately. A family shared by several services can have different owners at deployment time.
2. Follow explicit references to compute, images, target groups, log groups and configuration. Parse approved database fields in memory. Match endpoints against RDS instances, clusters and proxies. Keep logical database names scoped to their hosting resource.
3. Store each relationship with source, destination, evidence type, observation time and confidence. Distinguish declared configuration from observed use. Preserve ambiguous DNS matches and hidden configuration as unresolved.
4. Infer candidate business units using versioned keyword rules. Show the matching fields and rule IDs. Conflicting matches require review. Only a human decision establishes verified ownership.
5. Compare actual tags and pod labels with approved mappings. Report missing, matching, conflicting, shared, unverified and inaccessible resources separately. Support reverse lookup by database or host.

Use service inventory APIs to include never-tagged resources. Use the Kubernetes API for workload templates and pods. Report unreachable clusters and denied namespace access as gaps. Export sanitized observations, relationships and dated decisions as CSV and JSON. Include scan time and coverage in every report.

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

## 5. Delivery and acceptance

Follow the [development sequence and test requirements](AGENTS.md#development-sequence). Start with synthetic accounts and dummy workloads. Prove selection, configuration, cancellation, logging and failure handling before AWS integration. The configuration contract includes acceptance cases for the first implementation.

## AWS references

- [Organizations account enumeration](https://docs.aws.amazon.com/boto3/latest/reference/services/organizations/client/list_accounts.html)
- [Tagging API inventory limitations](https://docs.aws.amazon.com/boto3/latest/reference/services/resourcegroupstaggingapi/client/get_resources.html)
- [Container split cost allocation](https://docs.aws.amazon.com/cur/latest/userguide/split-cost-allocation-data.html)
