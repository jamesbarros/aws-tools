"""Emit only recognized references. Never export arbitrary environment values."""
import re
from lib.discovery import endpoint, node


def container_refs(report, source, container, variables):
    name = container["name"]
    image = container.get("image", "")
    if re.fullmatch(r"[\w./:@-]+", image) and "@" not in image.split("/")[0]:
        report.edge(source, "references", node("image", image, image), name + ".image")
    # Pair within one container and convention only.
    for host, database in (("DB_HOST", "DB_NAME"), ("DATABASE_HOST", "DATABASE_NAME"),
                           ("PGHOST", "PGDATABASE"), ("MYSQL_HOST", "MYSQL_DATABASE")):
        address = variables.get(host, "")
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", address):
            continue
        db = variables.get(database, "")
        if not re.fullmatch(r"[\w.-]+", db):
            db = ""
        report.edge(source, "references", endpoint(address), name + "." + host, db)
