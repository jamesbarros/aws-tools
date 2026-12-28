"""Trace regional ECS services, live tasks, revisions, hosts and configured routes.
python scripts/ecs_resources.py [--region REGION] [--expect-account ID]
Existing session. STS, ECS list/describe, EC2, Auto Scaling and ELBv2 reads.
TSV stdout, diagnostics stderr. Discard partial results on failure.
No secret reads, registration checks, SQL or changes. See docs/discovery.md.
"""
from collections import defaultdict

from _discovery import node, pages, run
from _workload import container_refs
from _rds_refs import extra_refs


def describe(ecs, method, key, **params):
    result = getattr(ecs, method)(**params)
    if result.get("failures"):
        raise RuntimeError(f"{method} returned failures: {result['failures'][0].get('reason')}")
    return result[key]


def definition(ecs, report, arn, overrides):
    td = ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]
    source = node("ecs-task-definition", arn)
    report.resource(source)
    for key in ("taskRoleArn", "executionRoleArn"):
        if td.get(key):
            report.edge(source, "uses", node("iam-role", td[key]), key)
    for volume in td.get("volumes", []):
        fs = volume.get("efsVolumeConfiguration", {}).get("fileSystemId")
        if fs:
            target = f"arn:{report.partition}:elasticfilesystem:{report.region}:{report.account}:file-system/{fs}"
            report.edge(source, "mounts", node("efs", target), "efsVolumeConfiguration")
    for c in td["containerDefinitions"]:
        env = {v["name"]: v.get("value", "") for v in c.get("environment", [])}
        name = c["name"]
        container_refs(report, source, c, env)
        extra_refs(report, source, name, env)
        for task, changes in overrides.get(name, []):
            # An override can change only the database name or only the host.
            merged = {**env, **changes}
            report.edge(task, "overrides", source, name)
            container_refs(report, task, {"name": name}, merged)
            extra_refs(report, task, name, merged)
        for secret in c.get("secrets", []):
            report.edge(source, "references", node("secret-reference", secret["valueFrom"]),
                        c["name"] + ".secrets.valueFrom")
        config = c.get("logConfiguration", {})
        options = config.get("options", {})
        driver = config.get("logDriver", "unspecified")
        report.edge(source, "logging", node("log-driver", driver), name)
        if driver == "awslogs" and options.get("awslogs-group") and options.get("awslogs-region"):
            group = options["awslogs-group"]
            log = f"arn:{report.partition}:logs:{options['awslogs-region']}:{report.account}:log-group:{group}"
            report.edge(source, "writes_to", node("log-group", log, group), name,
                        options.get("awslogs-stream-prefix", ""))


def placement(ecs, report, cluster, task, source, hosts, interfaces):
    instance = task.get("containerInstanceArn")
    if instance:
        if instance not in hosts:
            record, = describe(ecs, "describe_container_instances",
                               "containerInstances", cluster=cluster, containerInstances=[instance])
            hosts[instance] = record.get("ec2InstanceId")
        host = hosts[instance]
        if host and host.startswith("i-"):
            report.edge(source, "runs_on", report.ec2("ec2-instance", host), "containerInstanceArn")
    if task.get("launchType") == "FARGATE":
        report.edge(source, "runs_on", node("launch-type", "FARGATE"), "launchType")
    for attachment in task.get("attachments", []):
        for detail in attachment.get("details", []):
            if detail["name"] == "networkInterfaceId":
                eni = detail["value"]
                interfaces.add(eni)
                report.edge(source, "attached_to", report.ec2("network-interface", eni), "attachments")


def infrastructure(session, report, hosts, interfaces, groups):
    for host in set(hosts.values()):
        if not host or not host.startswith("i-"):
            continue
        client = session.client("autoscaling")
        for item in pages(client, "describe_auto_scaling_instances", "AutoScalingInstances", InstanceIds=[host]):
            name = item["AutoScalingGroupName"]
            asg, = client.describe_auto_scaling_groups(AutoScalingGroupNames=[name])["AutoScalingGroups"]
            report.edge(report.ec2("ec2-instance", host), "member_of",
                        node("autoscaling-group", asg["AutoScalingGroupARN"], name), "AutoScalingGroupName")
    for eni in sorted(interfaces):
        item, = session.client("ec2").describe_network_interfaces(NetworkInterfaceIds=[eni])["NetworkInterfaces"]
        source = report.ec2("network-interface", eni)
        report.edge(source, "belongs_to", report.ec2("subnet", item["SubnetId"]), "SubnetId")
        for sg in item["Groups"]:
            report.edge(source, "uses", report.ec2("security-group", sg["GroupId"]), "Groups")
    for arn in sorted(groups):
        group, = session.client("elbv2").describe_target_groups(TargetGroupArns=[arn])["TargetGroups"]
        for lb in group.get("LoadBalancerArns", []):
            report.edge(node("target-group", arn), "associated_with", node("load-balancer", lb),
                        "LoadBalancerArns")


def discover(session, report, args, *, enrich=True):
    ecs = session.client("ecs")
    definitions, interfaces, groups = set(), set(), set()
    hosts = {}
    overrides = defaultdict(lambda: defaultdict(list))
    for cluster in pages(ecs, "list_clusters", "clusterArns"):
        root = node("ecs-cluster", cluster)
        report.resource(root)
        info, = describe(ecs, "describe_clusters", "clusters", clusters=[cluster])
        providers = {}
        names = info.get("capacityProviders", [])
        for index in range(0, len(names), 10):
            for cp in describe(ecs, "describe_capacity_providers", "capacityProviders",
                               capacityProviders=names[index:index+10]):
                provider = node("capacity-provider", cp["capacityProviderArn"], cp["name"])
                providers[cp["name"]] = provider
                report.edge(root, "associated_with", provider, "capacityProviders")
                pool = cp.get("autoScalingGroupProvider", {}).get("autoScalingGroupArn")
                if pool:
                    report.edge(provider, "backed_by", node("autoscaling-group", pool), "autoScalingGroupArn")
        services = {}
        for arn in pages(ecs, "list_services", "serviceArns", cluster=cluster):
            service, = describe(ecs, "describe_services", "services", cluster=cluster, services=[arn])
            source = node("ecs-service", arn)
            services["service:" + service["serviceName"]] = source
            report.resource(source)
            report.edge(source, "belongs_to", root, "clusterArn")
            if service.get("taskDefinition"):
                td = service["taskDefinition"]
                definitions.add(td)
                report.edge(source, "configured_for", node("ecs-task-definition", td), "taskDefinition")
            for entry in service.get("capacityProviderStrategy", []):
                name = entry["capacityProvider"]
                report.edge(source, "configured_for", providers.get(name, node("provider-name", name)),
                            "capacityProviderStrategy")
            for entry in service.get("loadBalancers", []):
                if entry.get("targetGroupArn"):
                    group = entry["targetGroupArn"]
                    groups.add(group)
                    report.edge(source, "registered_with", node("target-group", group), "loadBalancers")
        for arn in pages(ecs, "list_tasks", "taskArns", cluster=cluster, desiredStatus="RUNNING"):
            task, = describe(ecs, "describe_tasks", "tasks", cluster=cluster, tasks=[arn])
            source = node("ecs-task", arn)
            report.resource(source)
            report.edge(source, "belongs_to", services.get(task.get("group"), root), "group/clusterArn")
            td = task["taskDefinitionArn"]
            definitions.add(td)
            report.edge(source, "uses", node("ecs-task-definition", td), "taskDefinitionArn")
            for override in task.get("overrides", {}).get("containerOverrides", []):
                if override.get("name"):
                    env = {v["name"]: v.get("value", "") for v in override.get("environment", [])}
                    if env:
                        overrides[td][override["name"]].append((source, env))
            placement(ecs, report, cluster, task, source, hosts, interfaces)
    for arn in sorted(definitions):
        definition(ecs, report, arn, overrides[arn])
    if enrich:
        infrastructure(session, report, hosts, interfaces, groups)


if __name__ == "__main__":
    run(discover, __doc__)
