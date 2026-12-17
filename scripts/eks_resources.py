"""Trace EKS controllers, pods, container references and node placement.
python scripts/eks_resources.py --context NAME [--context NAME ...] [--region REGION]
Existing AWS STS and EKS list/describe access. Trusted kubectl contexts need
cluster-wide list permissions (see docs/discovery.md). Read only, no Secret reads.
TSV stdout, diagnostics stderr. Discard output on failure. No ingress discovery.
"""
import json
import subprocess

from _discovery import node, pages, run
from _workload import container_refs


KINDS = ("deployments", "replicasets", "statefulsets", "daemonsets",
         "jobs", "cronjobs", "pods", "nodes")


def kubectl(context, *args):
    result = subprocess.run(["kubectl", "--context", context, *args],
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"kubectl {args[0]} {args[1]} failed for {context} (exit {result.returncode})")
    return json.loads(result.stdout)


def kube_node(cluster, kind, namespace, uid, name):
    label = f"{namespace}/{name}" if namespace else name
    return node("eks-" + kind.lower(), f"k8s:{cluster}/{uid}", label)


def pod_spec(report, source, cluster, namespace, spec):
    def reference(kind, name, evidence):
        key = f"k8s-ref:{cluster}/{namespace}/{kind}/{name}"
        report.edge(source, "references", node("eks-" + kind, key, name), evidence)

    if spec.get("serviceAccountName"):
        reference("serviceaccount", spec["serviceAccountName"], "serviceAccountName")
    for c in spec.get("containers", []) + spec.get("initContainers", []):
        env = {v["name"]: v["value"] for v in c.get("env", []) if "value" in v}
        container_refs(report, source, c, env)
        for v in c.get("env", []):
            value = v.get("valueFrom", {})
            for key in ("secretKeyRef", "configMapKeyRef"):
                if key in value:
                    reference(key[:-6].lower(), value[key]["name"], key)
        for entry in c.get("envFrom", []):
            for key in ("secretRef", "configMapRef"):
                if key in entry:
                    reference(key[:-3].lower(), entry[key]["name"], key)


def inventory(report, cluster, context):
    nodes = {}
    for kind in reversed(KINDS):  # Read nodes before resolving pod.nodeName.
        for obj in kubectl(context, "get", kind, "-A", "-o", "json")["items"]:
            meta = obj["metadata"]
            ns = meta.get("namespace", "")
            source = kube_node(cluster, obj["kind"], ns, meta["uid"], meta["name"])
            report.resource(source)
            report.edge(source, "belongs_to", node("eks-cluster", cluster), "context")
            for owner in meta.get("ownerReferences", []):
                parent = kube_node(cluster, owner["kind"], ns, owner["uid"], owner["name"])
                report.edge(source, "owned_by", parent, "ownerReferences")
            spec = obj["spec"]
            if kind == "nodes":
                nodes[meta["name"]] = source
                provider = spec.get("providerID", "")
                instance = provider.rsplit("/", 1)[-1]
                if provider.startswith("aws://") and instance.startswith("i-"):
                    report.edge(source, "backed_by", report.ec2("ec2-instance", instance), "providerID")
                continue
            if kind == "pods":
                name = spec.get("nodeName")
                if name:
                    target = nodes.get(name, node("node-reference", f"k8s-ref:{cluster}/nodes/{name}", name))
                    report.edge(source, "runs_on", target, "nodeName", obj.get("status", {}).get("phase", ""))
            else:
                if kind == "cronjobs":
                    spec = spec["jobTemplate"]["spec"]
                if "template" not in spec:
                    continue
                spec = spec["template"]["spec"]
            pod_spec(report, source, cluster, ns, spec)


def discover(session, report, args):
    eks = session.client("eks")
    contexts = {}
    for context in args.context:
        config = kubectl(context, "config", "view", "--minify", "-o", "json")
        entry, = config["clusters"]
        url = entry["cluster"]["server"].rstrip("/")
        if url in contexts:
            raise ValueError("Multiple contexts for the same cluster")
        contexts[url] = context
    clusters = {}
    for name in pages(eks, "list_clusters", "clusters"):
        info = eks.describe_cluster(name=name)["cluster"]
        if not info.get("endpoint"):
            raise RuntimeError(f"No endpoint available for {name}")
        clusters[info["endpoint"].rstrip("/")] = info["arn"]
    if contexts.keys() != clusters.keys():
        raise ValueError("Supply one matching --context per regional EKS cluster")
    for endpoint, cluster in clusters.items():
        report.resource(node("eks-cluster", cluster))
        inventory(report, cluster, contexts[endpoint])


if __name__ == "__main__":
    run(discover, __doc__, kubernetes=True)
