"""Count distinct resource and alarm ARNs and status rows in one ECS or RDS TSV.
python3 scripts/alarm_summary.py reports/ecs-alarms.tsv
Offline, no credentials. Summary stdout, invalid input stderr and exit 2.
"""
import argparse
from collections import Counter
import csv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report")
    args = parser.parse_args()
    resources, alarms = set(), set()
    statuses = Counter()
    try:
        with open(args.report, encoding="utf-8", newline="") as file:
            rows = csv.DictReader(file, delimiter="\t", strict=True)
            if not {"resource", "alarm_arn", "status"}.issubset(rows.fieldnames or []):
                parser.error("Expected an ECS or RDS alarm TSV")
            for row in rows:
                if None in row or None in row.values() or not row["resource"] or not row["status"]:
                    parser.error(f"Invalid alarm row at line {rows.line_num}")
                resources.add(row["resource"])
                if row["alarm_arn"]:
                    alarms.add(row["alarm_arn"])
                statuses[row["status"]] += 1
    except (OSError, csv.Error, UnicodeError) as error:
        parser.error(str(error))
    print("Unique resources:", len(resources))
    print("Unique alarms:", len(alarms))
    print("Status breakdown (rows):")
    for status, count in statuses.most_common():
        print(f"{status}\t{count}")


if __name__ == "__main__":
    main()
