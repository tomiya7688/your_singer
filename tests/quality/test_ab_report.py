"""AB集計CLIの入出力試験。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "tools/quality/ab_report.py"


class AbReportTests(unittest.TestCase):
    def test_report_and_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trials.json"
            path.write_text(
                json.dumps([{"preset": "classic", "model_a": "x", "model_b": "y", "winner": "a"}]),
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)[0]["wins"], {"x": 1, "y": 0})
            path.write_text("{}", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True
            )
            self.assertNotEqual(result.returncode, 0)
