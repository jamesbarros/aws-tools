"""Compare AWS log group ARNs with visible Grafana dashboards and managed rules.
GRAFANA_URL and GRAFANA_TOKEN required. GET only. TSV stdout, diagnostics stderr.
python scripts/grafana_log_refs.py ecs.tsv rds.tsv logs.tsv > grafana.tsv
Literal references are configuration evidence only. Never export query text.
"""
import csv
import http.client
import sys
from collections import defaultdict
from urllib.parse import quote
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.evidence import read
from lib.grafana import credentials, fetch, inventory


def panels(items):
    for panel in items:
        yield panel
        yield from panels(panel.get("panels", []))


def queries(get):
    """Yield object and data source IDs with each query. Do not evaluate expressions."""
    page = 1
    seen = set()
    while True:
        hits = get(f"/api/search?type=dash-db&limit=500&page={page}")
        if not isinstance(hits, list):
            raise ValueError("Invalid search response")
        if not hits:
            break
        for hit in hits:
            uid = hit["uid"]
            if uid in seen:
                raise ValueError("Repeated dashboard in search")
            seen.add(uid)
            dashboard = get("/api/dashboards/uid/" + quote(uid, safe=""))["dashboard"]
            for panel in panels(dashboard.get("panels", [])):
                for query in panel.get("targets", []):
                    source = query.get("datasource") or panel.get("datasource")
                    ds = source.get("uid") if isinstance(source, dict) else source
                    yield "dashboard", uid, panel.get("id", ""), ds, query
        page += 1
    rules = get("/api/v1/provisioning/alert-rules")
    if not isinstance(rules, list):
        raise ValueError("Invalid rule response")
    for rule in rules:
        for query in rule["data"]:
            yield "paused_rule" if rule.get("isPaused") else "rule", rule["uid"], "", query["datasourceUid"], query["model"]


def compare(rows, get):
    groups = defaultdict(set)
    for row in rows:
        for side in ("source", "target"):
            if row[side + "_type"] == "log-group":
                groups[row[side + "_id"]].add(row["relationship"])
    if not groups:
        raise ValueError("No AWS log group evidence")
    sources = {uid: org for org, uid, _, plugin, *_ in inventory(get("/api/datasources"), "")
               if plugin == "cloudwatch"}
    matches = defaultdict(list)
    for kind, uid, panel, ds, model in queries(get):
        if ds not in sources or (kind == "dashboard" and model.get("hide")):
            continue
        for entry in model.get("logGroups") or []:
            arn = entry.get("arn", "").removesuffix(":*")
            if arn in groups:
                matches[arn].append((kind, sources[ds], ds, uid, panel))
    for arn in sorted(groups):
        observed = "observed" if "retention_days" in groups[arn] else "unverified"
        for match in matches[arn] or [("no_exact_reference", "", "", "", "")]:
            yield (arn, observed, *match)


def main(paths):
    base, token = credentials()
    try:
        results = list(compare(read(paths), lambda path: fetch(base, token, path)))
    except (OSError, http.client.HTTPException, ValueError, KeyError, AttributeError, TypeError):
        sys.exit("Cannot compare log references. Check inputs, Grafana responses and permissions.")
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow("log_group_arn aws_inventory reference org_id datasource_uid object_uid panel_id".split())
    writer.writerows(results)


if __name__ == "__main__":
    main(sys.argv[1:])
