# Resource discovery pilot

Run from the repository root with Python 3.10+ on macOS or Linux. Use an existing authenticated AWS environment. No login, role switching or resource changes. The scripts call STS to display the effective identity. Supply --region or configure the Boto3 service region. Use --expect-account to reject a different account before inventory begins.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install boto3
python -m unittest discover -s tests
```

For an engineer-run pilot, select the intended profile and confirm access first. These commands illustrate one region.

```bash
python scripts/rds_resources.py --region us-east-1 > rds.tsv
python scripts/ecs_resources.py --region us-east-1 > ecs.tsv
python scripts/eks_resources.py --region us-east-1 --context demo-east > eks.tsv
```

Check each exit status immediately. Zero means the requested reads completed. Discard output from a failed command, even if it contains rows. Use bash pipefail with pipelines. Keep inventories private. Treat identifiers as text when importing into spreadsheets. No tool can establish completeness from the files alone.

## Follow the code

Each entry point parses arguments and passes a discovery function to lib/discovery.py. That helper checks identity, writes the provisional header and formats resource and relationship rows. lib/workload.py extracts selected database and image references. Keep the scripts and lib directories together under the repository root. No wrapper or shared state is needed.

| Script | Trace | Required reads beyond STS |
| --- | --- | --- |
| rds_resources.py | Regional instances and clusters to endpoints, cluster membership, subnet groups and security groups | RDS DescribeDBInstances and DescribeDBClusters |
| ecs_resources.py | Services including scaled-to-zero, running tasks, desired and actual revisions, placements, capacity pools, network interfaces and load balancers | ECS ListClusters, ListServices, ListTasks, DescribeClusters, DescribeServices, DescribeTasks, DescribeTaskDefinition, DescribeContainerInstances and DescribeCapacityProviders. EC2 DescribeNetworkInterfaces, Auto Scaling DescribeAutoScalingInstances, DescribeAutoScalingGroups and ELBv2 DescribeTargetGroups |
| eks_resources.py | Regional clusters through explicit kubectl contexts, controllers, pods, nodes and EC2 provider IDs | EKS ListClusters and DescribeCluster. Kubernetes list access to deployments, replicasets, statefulsets, daemonsets, jobs, cronjobs and pods across namespaces, plus nodes |

Repeat --context once per regional EKS cluster. Use trusted kubeconfig entries. The script compares each API server URL to EKS before reading workloads. The kubectl identity is determined by that context and can differ from the AWS caller. Private clusters need network access.

See [ECS dependencies and logging](ecs-logging.md) for the offline join and Grafana evidence.

## What to check

* Compare actual ECS task revisions with service configuration during a rollout. Capacity provider relationships describe scheduling options. Target groups describe configured routing, not verified live registrations.
* Follow Kubernetes owner references by UID. Compare pod specifications with controller templates. The pilot does not trace ingress, volumes on Kubernetes or pod IAM associations.
* Match normalized database hosts to RDS endpoints offline. Use paired variables or recognized ECS database URL paths for logical database names. Secret references remain opaque. No secret reads, SQL connections, proxy resolution, arbitrary connection string parsing or proof of traffic.
* Preserve analytics relationships for later exclusion from ownership inference. On-premises and unscanned consumers are invisible. One observed consumer never proves exclusivity.

Use synthetic tests to examine the flow before deciding which TSV fields to keep. Only resource and relationship rows are emitted. No completion markers. The operator decides which files belong together.

## Pilot boundaries

The ECS task query selects desired status RUNNING, so a task can still be starting. Service and task definition links are separate. The dependency report merges explicit environment overrides by task and container. Environment files, secrets and application runtime changes remain unknown. Fargate labels represent launch type only. Host networking, unused ASG members, host processes and scheduling restrictions are outside this pass. Do not infer exclusive ownership from a placement.

The parser pairs DB_HOST with DB_NAME, DATABASE_HOST with DATABASE_NAME, PGHOST with PGDATABASE and MYSQL_HOST with MYSQL_DATABASE within a container. It only exports simple hostname and database tokens. Unqualified hosts may have different meanings across networks. Confirm DNS scope before matching. Images are references, not resolved ECR repositories. The output includes names and infrastructure identifiers. Protect it accordingly.
