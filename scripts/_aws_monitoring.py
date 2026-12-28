"""Regional readers. Keep only monitoring evidence, never raw endpoints or queries."""
from urllib.parse import urlsplit

from _discovery import pages


def alarms(session):
    client = session.client("cloudwatch")
    fields = ("AlarmName AlarmArn ActionsEnabled Namespace MetricName Dimensions "
              "ComparisonOperator Threshold Statistic Period EvaluationPeriods "
              "DatapointsToAlarm StateValue TreatMissingData Unit").split()
    for page in client.get_paginator("describe_alarms").paginate(
            AlarmTypes=["MetricAlarm", "CompositeAlarm"]):
        for alarm in page.get("MetricAlarms", []) + page.get("CompositeAlarms", []):
            row = {key: alarm[key] for key in fields if key in alarm}
            row["complex"] = "AlarmRule" in alarm or "Metrics" in alarm or "EvaluationCriteria" in alarm
            row["topics"] = [a for a in alarm.get("AlarmActions", []) if ":sns:" in a]
            row["other_actions"] = len(alarm.get("AlarmActions", [])) - len(row["topics"])
            yield row


def destination(protocol, endpoint):
    if protocol in ("email", "email-json"):
        return "email"
    if protocol == "https":
        host = urlsplit(endpoint).hostname
        if host in ("hooks.slack.com", "hooks.slack-gov.com"):
            return "slack"
        if host in ("events.pagerduty.com", "events.eu.pagerduty.com"):
            return "pagerduty"
    return "unknown"


def topics(session):
    client = session.client("sns")
    for topic in pages(client, "list_topics", "Topics"):
        arn = topic["TopicArn"]
        routes = []
        for sub in pages(client, "list_subscriptions_by_topic", "Subscriptions", TopicArn=arn):
            uid = sub["SubscriptionArn"]
            status = "unconfirmed"
            if uid.startswith("arn:"):
                attrs = client.get_subscription_attributes(SubscriptionArn=uid)["Attributes"]
                status = "filtered" if attrs.get("FilterPolicy") else "configured"
                if attrs.get("PendingConfirmation") == "true":
                    status = "unconfirmed"
            routes.append([destination(sub["Protocol"], sub["Endpoint"]), status, uid])
        yield {"arn": arn, "routes": routes}


def databases(session):
    rds = session.client("rds")
    clusters = {}
    cluster_exports = {}
    for c in pages(rds, "describe_db_clusters", "DBClusters"):
        hosts = [c.get("Endpoint"), c.get("ReaderEndpoint"), *c.get("CustomEndpoints", [])]
        cluster_exports[c["DBClusterIdentifier"]] = c.get("EnabledCloudwatchLogsExports", [])
        clusters[c["DBClusterIdentifier"]] = [h for h in hosts if h]
    for db in pages(rds, "describe_db_instances", "DBInstances"):
        hosts = list(clusters.get(db.get("DBClusterIdentifier"), []))
        if db.get("Endpoint"):
            hosts.append(db["Endpoint"]["Address"])
        yield dict(arn=db["DBInstanceArn"], name=db["DBInstanceIdentifier"], hosts=hosts,
                   cluster=db.get("DBClusterIdentifier"),
                   exports=db.get("EnabledCloudwatchLogsExports", []),
                   cluster_exports=cluster_exports.get(db.get("DBClusterIdentifier"), []),
                   gib=db.get("AllocatedStorage"), engine=db["Engine"])


def capacity(session):
    """Include pool members even when no task or pod currently runs on them."""
    ecs = session.client("ecs")
    for cluster in pages(ecs, "list_clusters", "clusterArns"):
        for status in ("ACTIVE", "DRAINING"):
            ids = list(pages(ecs, "list_container_instances", "containerInstanceArns",
                             cluster=cluster, status=status))
            for i in range(0, len(ids), 100):
                result = ecs.describe_container_instances(cluster=cluster, containerInstances=ids[i:i+100])
                if result.get("failures"):
                    raise RuntimeError("DescribeContainerInstances incomplete")
                for item in result["containerInstances"]:
                    host = item.get("ec2InstanceId", "")
                    if host.startswith("i-"):
                        yield dict(cluster=cluster, host=host)
    eks = session.client("eks")
    for cluster in pages(eks, "list_clusters", "clusters"):
        for name in pages(eks, "list_nodegroups", "nodegroups", clusterName=cluster):
            group = eks.describe_nodegroup(clusterName=cluster, nodegroupName=name)["nodegroup"]
            for pool in group["resources"]["autoScalingGroups"]:
                yield dict(eks=cluster, pool=pool["name"], group=name)


def pools(session):
    for group in pages(session.client("autoscaling"), "describe_auto_scaling_groups",
                       "AutoScalingGroups", IncludeInstances=True):
        yield dict(name=group["AutoScalingGroupName"], arn=group["AutoScalingGroupARN"],
                   members=[i["InstanceId"] for i in group.get("Instances", [])])
