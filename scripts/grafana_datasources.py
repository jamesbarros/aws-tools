"""List visible data sources in one Grafana organization, read only.
Run python3 scripts/grafana_datasources.py with GRAFANA_URL (HTTPS base)
and GRAFANA_TOKEN (service account with data source read access).
One GET /api/datasources. TSV on stdout, errors on stderr. No files or AWS calls.
Grafana caps this endpoint. Visibility and configuration do not prove coverage.
"""
import csv
import http.client
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.grafana import credentials, fetch, inventory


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
