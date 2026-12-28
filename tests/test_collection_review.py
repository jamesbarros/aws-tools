"""Exercise the offline diagnostics with synthetic evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def invoke(name, text, *args):
    with tempfile.NamedTemporaryFile(mode="w") as f:
        f.write(text)
        f.flush()
        return subprocess.run([sys.executable, "-ES", SCRIPTS / name, f.name, *args],
                              capture_output=True, text=True, timeout=10)


class Diagnostics(unittest.TestCase):
    def test_partial_scan_preserves_legacy_denial_and_indirect_alarm(self):
        records = [dict(account="001", name="old", region="*", gaps={"account":"AccessDenied"}),
                   dict(account="002", name="new", region="east", gaps={}, alarms=[
                       dict(complex=True, inputs=[], AlarmName="parent", AlarmArn="arn1"),
                       dict(complex=True, inputs=[{}], AlarmName="math", AlarmArn="arn2")])]
        raw = "\n".join(map(json.dumps, records))
        gaps = invoke("collection_review.py", raw, "--gaps")
        self.assertEqual(gaps.returncode, 1, gaps.stderr)
        self.assertEqual(gaps.stdout.splitlines()[1:], ["001\told\t*\taccount\tAccessDenied"])
        alarms = invoke("collection_review.py", raw, "--indirect")
        self.assertEqual(alarms.returncode, 1, alarms.stderr)
        self.assertEqual(alarms.stdout.splitlines()[1:], ["002\tnew\teast\tparent\tarn1"])

    def test_multiple_subscriptions_and_missing_alarm(self):
        raw = "resource\talarm_arn\tstatus\na\tx\tconfigured\na\tx\tconfigured\nb\t\tno_dimension_match\n"
        p = invoke("alarm_summary.py", raw)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.splitlines(), ["Unique resources: 2", "Unique alarms: 1",
                         "Status breakdown (rows):", "configured\t2", "no_dimension_match\t1"])

    def test_bad_files_are_not_empty_successes(self):
        for result in (invoke("collection_review.py", "", "--gaps"), invoke("alarm_summary.py", "wrong")):
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
