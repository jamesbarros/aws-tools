"""Discovery TSV format, including repeated organization headers."""
import csv

HEADER = ("record_type account_id region source_type source_id source_name "
          "relationship target_type target_id target_name qualifier evidence "
          "discovered_by observed_at").split()


def read(paths):
    for path in paths:
        with open(path, newline="", encoding="utf-8") as file:
            rows = csv.DictReader(file, delimiter="\t")
            if rows.fieldnames != HEADER:
                raise ValueError(f"{path}: expected discovery TSV")
            for row in rows:
                if None in row or None in row.values():
                    raise ValueError(f"{path}: malformed row {rows.line_num}")
                if list(row.values()) != HEADER:  # aws_org_run repeats each header
                    yield row
