"""List visible data sources in one Grafana organization, read only.
Run python3 scripts/grafana_datasources.py with GRAFANA_URL (HTTPS base)
and GRAFANA_TOKEN (service account with data source read access).
One GET /api/datasources. TSV on stdout, errors on stderr. No files or AWS calls.
Grafana caps this endpoint. Visibility and configuration do not prove coverage.
"""
import csv
import http.client
import json
import os
import sys
from urllib.parse import quote, urlsplit


def fetch(base, token, path="/api/datasources"):
    url = urlsplit(base)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.query or url.fragment or "\\" in base or any(c.isspace() for c in base)):
        sys.exit("GRAFANA_URL must be an HTTPS base URL without credentials, query or fragment")
    connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=30)
    try:
        connection.request("GET", url.path + path,
                           headers={"Authorization": "Bearer " + token})
        response = connection.getresponse()
        if response.status != 200:
            sys.exit(f"Grafana GET {path} failed (HTTP {response.status})")
        return json.load(response)
    finally:
        connection.close()


def inventory(sources, base):
    if not isinstance(sources, list):
        raise ValueError
    for source in sources:
        org, uid = source["orgId"], source["uid"]
        name, plugin, default = source["name"], source["type"], source["isDefault"]
        if (type(org) is not int or type(default) is not bool
                or not all(isinstance(v, str) and v for v in (uid, name, plugin))):
            raise ValueError
        link = f"{base}/connections/datasources/edit/{quote(uid, safe='')}?orgId={org}"
        yield org, uid, name, plugin, str(default).lower(), link


def credentials():
    base = os.environ.get("GRAFANA_URL", "").rstrip("/")
    token = os.environ.get("GRAFANA_TOKEN", "")
    if not base or not token.strip() or any(c.isspace() for c in token):
        sys.exit("Set GRAFANA_URL and GRAFANA_TOKEN")
    return base, token


def main():
    base, token = credentials()
    try:
        rows = list(inventory(fetch(base, token), base))
    except (OSError, http.client.HTTPException):
        sys.exit("Grafana connection failed. Check network, TLS and server availability.")
    except (ValueError, KeyError, TypeError):
        sys.exit("Invalid Grafana URL or data source response. Check endpoint and API version.")

    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(["org_id", "uid", "name", "type", "is_default", "settings_url"])
    writer.writerows(rows)


if __name__ == "__main__":
    main()
