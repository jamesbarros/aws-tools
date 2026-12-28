"""Keep entry points usable from Jenkins and shared modules independent of scripts."""
import ast
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Layout(unittest.TestCase):
    def test_no_command_imports(self):
        commands = {p.stem for p in (ROOT / "scripts").glob("*.py")} | {"scripts"}
        for folder in ("scripts", "lib"):
            for path in (ROOT / folder).glob("*.py"):
                tree = ast.parse(path.read_text())
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imports = [a.name for a in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        imports = [node.module or ""]
                    else:
                        continue
                    for name in imports:
                        self.assertNotIn(name.split(".")[0], commands, str(path))

    def test_offline_report_outside_checkout(self):
        with tempfile.TemporaryDirectory() as cwd:
            path = Path(cwd) / "empty.jsonl"
            path.write_text("")
            result = subprocess.run(
                [sys.executable, "-ES", ROOT / "scripts/ecs_alarms.py", path],
                cwd=cwd, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("No evidence", result.stderr)
            self.assertEqual(result.stdout, "")
