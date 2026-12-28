"""Grafana read-only HTTP requests and data source metadata."""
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
