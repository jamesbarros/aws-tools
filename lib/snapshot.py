"""Read JSONL snapshots without AWS credentials. Keep explicit collection gaps."""
import json


def load(paths, sections, inventory=None):
    """Reject empty, duplicate, incompatible or incomplete evidence."""
    records = []
    seen = set()
    for path in paths:
        with open(path, encoding="utf-8") as file:
            for line in file:
                record = json.loads(line)
                key = record["account"], record["region"]
                if key in seen:
                    raise ValueError(f"Duplicate account/region {key}")
                seen.add(key)
                records.append(record)
                gaps = record["gaps"]
                # Failed account discovery has no regional inventory.
                if record["region"] == "*" and "account" in gaps:
                    continue
                if inventory and record.get("inventory") != inventory:
                    raise ValueError(f"Expected {inventory} in {key}")
                for section in sections:
                    if section not in record and section not in gaps:
                        raise ValueError(f"Missing {section} in {key}")
    if not records:
        raise ValueError("No evidence")
    return records
