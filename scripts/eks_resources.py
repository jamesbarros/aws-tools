"""Trace EKS controllers, pods, container references and node placement.
python scripts/eks_resources.py --context NAME [--context NAME ...] [--region REGION]
Existing AWS STS and EKS list/describe access. Trusted kubectl contexts need
cluster-wide list permissions (see docs/discovery.md). Read only, no Secret reads.
TSV stdout, diagnostics stderr. Discard output on failure. No ingress discovery.
"""
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.eks import discover
from lib.discovery import run


if __name__ == "__main__":
    run(discover, __doc__, kubernetes=True)
