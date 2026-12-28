"""Parse ECS plaintext endpoint evidence locally. Never emit a raw URL or userinfo."""
import re
from urllib.parse import urlsplit

from lib.discovery import endpoint

RDS = re.compile(r"(?:[a-z0-9-]+\.)+rds\.amazonaws\.com(?:\.cn)?", re.I)
TOKEN = re.compile(r"[\w.-]+")
HOST_KEYS = {"DB_HOST": "DB_NAME", "DATABASE_HOST": "DATABASE_NAME",
             "PGHOST": "PGDATABASE", "MYSQL_HOST": "MYSQL_DATABASE"}


def reference(value):
    """Accept a bare RDS host[:port] or single-host database URL, including JDBC."""
    if not value or any(c.isspace() for c in value):
        return None
    url = value.removeprefix("jdbc:")
    if "://" not in url:
        if not re.fullmatch(r"[\w.-]+(?::[0-9]+)?", url):
            return None
        url = "//" + url
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").rstrip(".")
        if parsed.port == 0:
            return None
    except ValueError:
        return None
    if "," in parsed.netloc.rsplit("@", 1)[-1] or not RDS.fullmatch(host):
        return None
    db = ""
    if parsed.scheme in {"postgres", "postgresql", "mysql", "mariadb", "cockroachdb"}:
        candidate = parsed.path.removeprefix("/")
        if TOKEN.fullmatch(candidate):
            db = candidate
    return host, db


def extra_refs(report, source, name, env):
    for key, value in env.items():
        if not TOKEN.fullmatch(key):
            continue
        if key in HOST_KEYS and re.fullmatch(r"[a-zA-Z0-9_.-]+", value):
            continue  # Already paired by container_refs.
        match = reference(value)
        if match:
            host, db = match
            if key in HOST_KEYS and not db:
                candidate = env.get(HOST_KEYS[key], "")
                if TOKEN.fullmatch(candidate):
                    db = candidate
            report.edge(source, "references", endpoint(host), name + "." + key, db)
