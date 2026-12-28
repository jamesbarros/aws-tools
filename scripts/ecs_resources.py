"""Trace regional ECS services, live tasks, revisions, hosts and configured routes.
python scripts/ecs_resources.py [--region REGION] [--expect-account ID]
Existing session. STS, ECS list/describe, EC2, Auto Scaling and ELBv2 reads.
TSV stdout, diagnostics stderr. Discard partial results on failure.
No secret reads, registration checks, SQL or changes. See docs/discovery.md.
"""
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.ecs import discover
from lib.discovery import run


if __name__ == "__main__":
    run(discover, __doc__)
