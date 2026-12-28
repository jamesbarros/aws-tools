"""List collection gaps or indirect alarms in a saved snapshot across all accounts.
python3 scripts/collection_review.py aws.jsonl --gaps  (or --indirect)
Offline, no credentials. TSV stdout. Exit 1 for recorded gaps, 2 for invalid input.
"""
import argparse
import csv
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.snapshot import load


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--gaps", action="store_true")
    mode.add_argument("--indirect", action="store_true")
    args = parser.parse_args()
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    try:
        records = load([args.snapshot], ("alarms",))
        fields = ["section", "reason"] if args.gaps else ["alarm_name", "alarm_arn"]
        writer.writerow(["account", "account_name", "region", *fields])
        for record in records:
            location = [record["account"], record["name"], record["region"]]
            if args.gaps:
                for section, reason in record["gaps"].items():
                    writer.writerow([*location, section, reason])
            else:
                for alarm in record.get("alarms", []):
                    if alarm["complex"] and not alarm["inputs"]:
                        writer.writerow([*location, alarm["AlarmName"], alarm["AlarmArn"]])
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as error:
        parser.error(f"Invalid or unreadable snapshot ({type(error).__name__})")
    if any(r["gaps"] for r in records):
        print("Partial inventory. Review --gaps before drawing conclusions.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
