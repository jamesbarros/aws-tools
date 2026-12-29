"""One-command, read-only ECS/RDS organization audit.

Example:
  python scripts/monitoring_audit.py --all --role OrganizationReadRole \
      --region us-east-1 --output-dir reports/audit-2026-12-29

Raw JSONL is the authoritative evidence; TSVs are reproducible derived views.
Requires boto3 and PyYAML. See docs/monitoring-cli.md.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run(command, output, *, input_path=None):
    """Stream stdout to a private file; preserve stderr and subprocess exit code."""
    temp = output.with_name(output.name + ".partial")
    try:
        with temp.open("x", encoding="utf-8") as stream:
            completed = subprocess.run(command, cwd=ROOT, stdout=stream, check=False)
        if completed.returncode < 0:
            raise RuntimeError(f"Process terminated by signal {-completed.returncode}")
        if input_path is not None and not input_path.exists():
            raise RuntimeError(f"Evidence file not found: {input_path}")
        temp.replace(output)
        return completed.returncode
    finally:
        if temp.exists():
            temp.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--all", action="store_true", required=True,
                        help="Explicitly authorize scanning all active organization accounts")
    parser.add_argument("--role", required=True, help="Read-only role trusted by member accounts")
    regions = parser.add_mutually_exclusive_group(required=True)
    regions.add_argument("--region", action="append", help="Repeat for multiple regions")
    regions.add_argument("--all-regions", action="store_true")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--policy", type=Path, default=ROOT / "config/monitoring.yaml")
    args = parser.parse_args()
    if not args.all or not args.role.strip():
        parser.error("Explicit --all and nonempty --role are required")
    if not args.policy.is_file():
        parser.error(f"Policy not found: {args.policy}")
    directory = args.output_dir.expanduser().resolve()
    if directory.exists() and any(directory.iterdir()):
        parser.error("Output directory must be new or empty; never overwrite audit evidence")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    original_umask = os.umask(0o077)
    try:
        evidence = directory / "evidence.jsonl"
        collector = [sys.executable, str(ROOT / "scripts/collect_monitoring.py"),
                     "--all", "--role", args.role, "--ecs-rds-only"]
        if args.all_regions:
            collector.append("--all-regions")
        else:
            for region in args.region:
                collector.extend(["--region", region])
        started = datetime.now(timezone.utc).isoformat()
        print("Collecting ECS/RDS, CloudWatch and SNS evidence", file=sys.stderr)
        collection_rc = run(collector, evidence)
        reports = {
            "monitoring.tsv": [sys.executable, str(ROOT / "scripts/check_monitoring.py"),
                               "--policy", str(args.policy.resolve()), str(evidence)],
            "ecs-alarms.tsv": [sys.executable, str(ROOT / "scripts/ecs_alarms.py"), str(evidence)],
            "rds-alarms.tsv": [sys.executable, str(ROOT / "scripts/rds_alarms.py"), str(evidence)],
        }
        results = {}
        for filename, command in reports.items():
            print("Generating", filename, file=sys.stderr)
            results[filename] = run(command, directory / filename, input_path=evidence)
        manifest = {
            "schema_version": 1,
            "started_utc": started,
            "finished_utc": datetime.now(timezone.utc).isoformat(),
            "evidence": evidence.name,
            "reports": list(reports),
            "collector_exit_code": collection_rc,
            "report_exit_codes": results,
            "status": "complete" if collection_rc == 0 and all(v == 0 for v in results.values())
                      else "incomplete",
            "note": "Nonzero exit means collection gaps or report errors; inspect stderr and evidence.",
        }
        (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                                   encoding="utf-8")
        print(json.dumps({"output_dir": str(directory), "status": manifest["status"]}),
              file=sys.stderr)
        return 0 if manifest["status"] == "complete" else 1
    finally:
        os.umask(original_umask)


if __name__ == "__main__":
    sys.exit(main())
