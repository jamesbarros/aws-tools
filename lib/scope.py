"""Follow production workload placement and database references across regional snapshots."""
from collections import defaultdict, deque


POLICY = dict(include=["-prod"], exclude=["non-prod"], case_sensitive=False)


def production(name, policy=POLICY):
    """Apply exclusions to each name independently."""
    def contains(words):
        return any((w in name if policy["case_sensitive"] else w.casefold() in name.casefold())
                   for w in words)
    return contains(policy["include"]) and not contains(policy["exclude"])


def scope(records, policy):
    def matches(name):
        return production(name, policy)

    endpoints = defaultdict(list)
    for record in records:
        for db in record.get("databases", []):
            for host in db["hosts"]:
                endpoints[host.lower().rstrip(".")].append((record, db))

    targets, unresolved = {}, []
    for r in records:
        account_match = matches(r["name"])
        edges = r.get("ecs", []) + r.get("eks", [])
        children = defaultdict(set)
        seeds = {}
        pools = {p["name"]: p["arn"] for p in r.get("pools", [])}

        for pool in r.get("pools", []):
            for host in pool["members"]:
                children[pool["arn"]].add(host)
                children[host].add(pool["arn"])

        def seed(key, name):
            if account_match or matches(name):
                seeds[key] = r["name"] if account_match else name

        for source, rel, target, _, _ in edges:
            kind, key, name = source
            if kind.startswith(("ecs-", "eks-")):
                for component in name.split("/"):
                    seed(key, component)
            if rel in ("belongs_to", "owned_by"):
                children[target[1]].add(key)
            if target[0] in ("ecs-task-definition", "capacity-provider", "autoscaling-group",
                             "eks-node", "ec2-instance"):
                children[key].add(target[1])
            if target[0] == "ec2-instance":
                children[target[1]].add(target[2])
            if target[0] == "ecs-task-definition" and matches(target[2]):
                seeds[key] = target[2]

        for item in r.get("capacity", []):
            if "host" in item:
                children[item["cluster"]].add(item["host"])
                seed(item["cluster"], item["cluster"].split("/")[-1])
            elif item["pool"] in pools:
                arn = pools[item["pool"]]
                seed(arn, item["group"])
                seed(arn, item["eks"])
                children[f'arn:{r["partition"]}:eks:{r["region"]}:{r["account"]}:cluster/{item["eks"]}'].add(arn)
            else:
                unresolved.append((r, item["pool"], "missing EKS node pool"))

        # Traverse only capacity and workload edges. Never propagate via a shared DB.
        for platform in ("ecs", "eks"):
            roots = {k: v for k, v in seeds.items() if f":{platform}:" in k}
            for item in r.get("capacity", []):
                if platform == "eks" and item.get("pool") in pools:
                    pool = pools[item["pool"]]
                    if pool in seeds:
                        roots[pool] = seeds[pool]
            queue = deque(roots)
            while queue:
                key = queue.popleft()
                for child in sorted(children[key]):
                    if child not in roots:
                        roots[child] = roots[key]
                        queue.append(child)
            for host, reason in roots.items():
                if host.startswith("i-"):
                    arn = f'arn:{r["partition"]}:ec2:{r["region"]}:{r["account"]}:instance/{host}'
                    targets.setdefault((platform + "_ec2", arn), (r, host, None, reason))
            for source, _, target, evidence, dbname in edges:
                if source[1] not in roots:
                    continue
                if target[0] == "node-reference":
                    unresolved.append((r, source[1], "node unresolved " + target[2]))
                if target[0] != "dns-endpoint":
                    continue
                reason = f"{roots[source[1]]} via {source[1]} {evidence} {target[1]}/{dbname}"
                matches_db = endpoints.get(target[1], [])
                if not matches_db:
                    unresolved.append((r, source[1], reason))
                for owner, db in matches_db:
                    targets.setdefault(("rds_instance", db["arn"]), (owner, db["name"], db, reason))
    return targets, unresolved
